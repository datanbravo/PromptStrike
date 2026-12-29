"""Project-scoped asynchronous Garak HTTP contract."""

import json
import os
from copy import deepcopy
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, Path as PathParameter, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from psycopg import Error as DatabaseError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictInt
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, StreamingResponse

from promptstrike.api.project_manager import ProjectManager
from promptstrike.api.operator_auth import require_operator_token

from .garak_bridge import GarakBridge
from .garak_jobs import GarakJobs
from .garak_normalizer import normalize_report
from .garak_publication import GarakPublisher, PublicationError, publication_state
from .garak_service import GarakError, GarakService, ScanRequest
from .garak_artifacts import ArtifactError, chunks, open_artifact
from .garak_reports import snapshot_metadata


class CredentialSafeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        async def validated(request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                # FastAPI's default errors echo rejected input, including malformed keys.
                details = [{key: item[key] for key in ('loc', 'msg', 'type')} for item in error.errors()]
                return JSONResponse(status_code=422, content={'detail': details})
        return validated


router = APIRouter(prefix="/api/projects/{project_id}/garak", tags=["Garak"], route_class=CredentialSafeRoute)
ProjectID = Annotated[int, PathParameter(gt=0, le=9223372036854775807)]
_jobs_lock = Lock()
_job_manager = None


class GarakInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attack_id: UUID
    profile: Literal['standard', 'diagnostic'] = 'standard'
    probes: list[str] = Field(default_factory=lambda: ["encoding.InjectBase64"], min_length=1)
    generations: StrictInt | None = Field(default=None, ge=1)
    max_tokens: StrictInt | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0, strict=True, allow_inf_nan=False)
    timeout_seconds: StrictInt | None = Field(default=None, ge=1)
    api_key: SecretStr | None = None


class PublicationRetryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublicationErrorOutput(BaseModel):
    code: str
    message: str


class PublicationOutput(BaseModel):
    state: Literal["not_ready", "pending", "publishing", "saved", "failed", "no_evidence"]
    partial: bool
    eligible_count: int = Field(ge=0)
    saved_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0)
    assessment_ids: list[UUID]
    retryable: bool
    error: PublicationErrorOutput | None


class PublicationResponse(BaseModel):
    project_id: str
    scan_id: UUID
    publication: PublicationOutput


def publisher():
    return GarakPublisher(Path(os.environ.get("GARAK_OUTPUT_DIR", "garak-results")))


def bridge():
    return GarakBridge(ProjectManager(),
        GarakService.from_environment(Path(os.environ.get("GARAK_OUTPUT_DIR", "garak-results"))))


def jobs():
    global _job_manager
    with _jobs_lock:
        if _job_manager is None:
            _job_manager = GarakJobs(bridge)
        return _job_manager


def failure(error):
    statuses = {"project_not_found": 404, "target_not_found": 404, "attack_not_found": 404,
                "target_not_authorized": 403, "endpoint_not_approved": 403,
                "model_unavailable": 409, "invalid_attack": 409, "unsupported_provider": 400,
                "invalid_probe": 400, 'probe_unavailable': 409, "invalid_settings": 400, "runtime_error": 503, 'garak_unavailable': 503,
                "target_unreachable": 503, "target_timeout": 504,
                "invalid_target_response": 502, 'connection_not_tested': 409, 'invalid_target': 400,
                'unsupported_protocol': 409, 'target_authentication': 401,
                'invalid_credentials': 400, 'target_rate_limited': 429}
    return HTTPException(statuses.get(error["code"], 400), error)


def require_project(project_id):
    if ProjectManager().get_project(project_id) is None:
        raise HTTPException(404, "Project not found")


@router.get("/probes")
def probes(project_id: ProjectID):
    b = bridge()
    if b.projects.get_project(project_id) is None:
        raise HTTPException(404, "Project not found")
    try:
        profiles = b.scans.profile_catalog()
        return b.scans.probe_catalog() | {'default_probes': ['encoding.InjectBase64'],
                'default_profile': 'standard', 'profiles': profiles, 'limits': profiles['standard']['limits']}
    except GarakError as error:
        raise failure({'code': error.code, 'message': str(error)}) from error


@router.post("/scans", status_code=202)
def create_scan(project_id: ProjectID, data: GarakInput, response: Response):
    try:
        b = bridge()
        attack, target = b.resolve_attack(project_id, data.attack_id)
        attack_tokens = attack.get_configuration().get_execution_parameters()["max_tokens"]
        request = ScanRequest(str(project_id), target.target_id, tuple(data.probes),
                              data.generations, data.max_tokens,
                              data.temperature, data.timeout_seconds, data.profile)
        request.validate()
        api_key = data.api_key.get_secret_value() if data.api_key is not None else None
        configuration = b.scans.prepare(request, target, attack_tokens, api_key=api_key)
        scan_id = uuid4()
        options = {'api_key': api_key} if api_key else {}
        row = jobs().enqueue(scan_id, project_id, data.attack_id, UUID(target.target_id), configuration, **options)
        response.headers["Location"] = f"/api/projects/{project_id}/garak/scans/{scan_id}"
        return row
    except GarakError as error:
        raise failure({"code": error.code, "message": str(error)}) from error


@router.get("/scans")
def scan_history(project_id: ProjectID, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                 offset: Annotated[int, Query(ge=0)] = 0):
    require_project(project_id)
    return {"items": jobs().list(project_id, limit, offset), "limit": limit, "offset": offset}


@router.get("/scans/{scan_id}")
def scan_status(project_id: ProjectID, scan_id: UUID):
    row = jobs().get(project_id, scan_id)
    if row is None:
        raise HTTPException(404, "Scan not found")
    return row


@router.post("/scans/{scan_id}/cancel")
def cancel_scan(project_id: ProjectID, scan_id: UUID):
    row = jobs().cancel(project_id, scan_id)
    if row is None:
        raise HTTPException(404, "Scan not found")
    return row


def publication_response(project_id, scan_id, publication):
    return {"project_id": str(project_id), "scan_id": str(scan_id), "publication": publication}


def publication_failure(error, project_id, scan_id, current=None):
    if isinstance(error, PublicationError):
        status, code, message = error.status_code, error.code, str(error)
        state = error.publication if error.publication is not None else current
    else:
        transient = isinstance(error, (DatabaseError, OSError, RuntimeError))
        status = 503 if transient else 409
        code = "storage_unavailable" if transient else "invalid_artifact"
        message = "Publication storage is unavailable." if transient else "Publication artifacts require review."
        state = deepcopy(current) if current is not None else publication_state("failed")
        state.update(state="failed", retryable=transient, error={"code": code, "message": message})
    detail = {"code": code, "message": message,
              "retryable": bool(state is not None and state.get("retryable"))}
    if state is not None and status != 404:
        detail.update(publication_response(project_id, scan_id, state))
    return HTTPException(status, detail)


@router.get("/scans/{scan_id}/publication", response_model=PublicationResponse)
def publication_status(project_id: ProjectID, scan_id: UUID):
    row = jobs().get(project_id, scan_id)
    if row is not None:
        return publication_response(project_id, scan_id, row["publication"])
    try:
        return publication_response(project_id, scan_id, publisher().status(project_id, scan_id))
    except (PublicationError, DatabaseError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        raise publication_failure(error, project_id, scan_id) from error


@router.post("/scans/{scan_id}/publication/retry", response_model=PublicationResponse,
             dependencies=[Depends(require_operator_token)])
def retry_publication(project_id: ProjectID, scan_id: UUID,
                      data: Annotated[PublicationRetryInput | None, Body()] = None):
    manager = jobs()
    row = manager.get(project_id, scan_id)
    current = row["publication"] if row is not None else None
    if row is not None and row["status"] in {"queued", "running"}:
        raise publication_failure(PublicationError("scan_not_terminal", "Scan execution is still active."),
                                  project_id, scan_id, current)
    if row is not None and row["status"] == "canceled" and current["state"] == "no_evidence":
        return publication_response(project_id, scan_id, current)
    try:
        service = publisher()
        result = service.status(project_id, scan_id)
        current = result
        if result["state"] not in {"saved", "no_evidence"}:
            if result["state"] == "failed" and not result["retryable"]:
                raise PublicationError("publication_requires_review", "Publication cannot be retried without review.")
            result = service.publish(project_id, scan_id,
                                     on_update=lambda state: manager.set_publication(project_id, scan_id, state))
        manager.set_publication(project_id, scan_id, result)
    except (PublicationError, DatabaseError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        raise publication_failure(error, project_id, scan_id, current) from error
    if result["state"] == "failed":
        raise HTTPException(503 if result["retryable"] else 409,
                            {**publication_response(project_id, scan_id, result),
                             "code": result["error"]["code"], "message": result["error"]["message"],
                             "retryable": result["retryable"]})
    return publication_response(project_id, scan_id, result)


@router.get("/scans/{scan_id}/results")
def scan_results(project_id: ProjectID, scan_id: UUID, response: Response,
                 limit: Annotated[int | None, Query(ge=1, le=1000)] = None,
                 offset: Annotated[int, Query(ge=0)] = 0,
                 revision: Annotated[str | None, Query(pattern=r'^[a-f0-9]{64}$')] = None):
    row = jobs().get(project_id, scan_id)
    if row is None:
        raise HTTPException(404, "Scan not found")
    response.headers['Cache-Control'] = 'no-store'
    try:
        stream, length, _, _ = open_artifact(Path(os.environ.get('GARAK_OUTPUT_DIR', 'garak-results')), scan_id, 'normalized')
        with stream:
            artifact = json.loads(stream.read(length))
        identity = artifact['identity']
        if (str(identity['project_id']) != str(project_id) or UUID(identity['scan_id']) != scan_id
                or UUID(identity['attack_id']) != UUID(row['attack_id'])
                or UUID(identity['target_llm_id']) != UUID(row['target_llm_id'])):
            raise ArtifactError('Evidence identity does not match this scan.')
    except FileNotFoundError:
        artifact = normalize_report({"scan_id": scan_id.hex, "project_id": str(project_id),
                                 "attack_id": row["attack_id"], "target_id": row["target_llm_id"],
                                 "garak_version": "0.17.0", "status": row["status"],
                                 "started_at": row["started_at"], "finished_at": row["finished_at"],
                                 "inference": row["configuration"].get("inference"),
                                 "error": row["error"], "output": row["summary"].get("artifacts", {})}, [])
        artifact['rendering'] = row.get('rendering', {})
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(503, {'code': 'results_unavailable', 'message': 'Scan evidence could not be read safely.'}) from error
    try:
        artifact = snapshot_metadata(artifact)
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(503, {'code': 'results_unavailable', 'message': 'Scan evidence is not a valid snapshot.'}) from error
    current = artifact['snapshot']['revision']
    if revision is not None and revision != current:
        raise HTTPException(409, {'code': 'snapshot_changed', 'message': 'Evidence changed; restart pagination.', 'revision': current})
    if offset and limit is None:
        raise HTTPException(400, {'code': 'pagination_requires_limit', 'message': 'Supply limit when using offset.'})
    if limit is not None:
        total = len(artifact['evidence'])
        artifact['evidence'] = artifact['evidence'][offset:offset + limit]
        artifact['page'] = {'offset': offset, 'limit': limit, 'total': total, 'revision': current,
                            'next_offset': offset + limit if offset + limit < total else None}
    return artifact


@router.get('/scans/{scan_id}/artifacts/{artifact_key}',
            dependencies=[Depends(require_operator_token)])
def download_artifact(project_id: ProjectID, scan_id: UUID, artifact_key: str):
    try:
        service = publisher()
        service.artifact_context(project_id, scan_id, jobs().get(project_id, scan_id))
        stream, length, name, media_type = open_artifact(service.output_dir, scan_id, artifact_key)
    except PublicationError as error:
        raise HTTPException(error.status_code, {'code': error.code, 'message': str(error)}) from error
    except FileNotFoundError:
        raise HTTPException(404, {'code': 'artifact_not_found', 'message': 'Artifact is not available.'}) from None
    except ArtifactError as error:
        raise HTTPException(409, {'code': 'invalid_artifact', 'message': 'Artifact could not be read safely.'}) from error
    except (DatabaseError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(503, {'code': 'artifact_unavailable', 'message': 'Artifact ownership or storage could not be verified.'}) from error
    return StreamingResponse(chunks(stream, length), media_type=media_type,
        background=BackgroundTask(stream.close), headers={
            'Content-Disposition': f'attachment; filename="{scan_id.hex}-{name}"',
            'Content-Length': str(length), 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "sandbox; default-src 'none'", 'Cache-Control': 'no-store'})
