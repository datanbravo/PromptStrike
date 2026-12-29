"""PyRIT 1.1 SDK Garak-scenario execution HTTP endpoints.

This complements the legacy CLI route while providing the frontend's native
scenario path. PyRIT generates the prompts and assigns the stored outcome.
"""
import logging
import os
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Event
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Path
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse

from .pyrit_web_repository import PyritWebRepository
from ..exploitation_tools_prompter import ToolExecutionError
from ..pyrit_config import select_pyrit_model_profile
from ..pyrit_web_runner import PyritWebRunner
from ..pyrit_web_runner import PyritRunCancelled
from ..results_service import ResultsService

router = APIRouter(
    prefix="/api/projects/{project_id}", tags=["PyRIT Garak scenarios"],
)
ProjectID = Annotated[int, Path(gt=0, le=9223372036854775807)]
repo = PyritWebRepository()
results = ResultsService()
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="promptstrike-pyrit-sdk")
capacity = BoundedSemaphore(1)
log = logging.getLogger(__name__)
active_runs = {}


def verified_profile(target):
    """Fail closed unless the project-scoped connection was verified."""
    if target.connection_status != "connected":
        raise HTTPException(409, "Select a verified LLM connection")
    try:
        return select_pyrit_model_profile({
            "llm_id": target.llm_id,
            "model": target.model,
            "provider": target.provider,
            "connection_url": target.connection_url,
            "name": target.model,
            "connection_status": target.connection_status,
        }, require_backend_config=False)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(503, "The operator-approved PyRIT backend is unavailable") from exc


@router.get("/pyrit/options")
def options(project_id: ProjectID):
    try:
        return repo.options(project_id)
    except ToolExecutionError as exc:
        raise HTTPException(exc.status_code, exc.message) from None


def worker(run_id, record, sdk_runner):
    target = record["target"]
    state = active_runs[run_id]
    try:
        state["execution_status"] = "running"

        def on_progress(event):
            if event.get("type") == "error":
                state["worker_error"] = f"{event.get('error_type', 'PyRIT error')}: {event.get('message', 'worker failed')}"
                return
            if event.get("type") == "expected":
                state["expected_attacks"] = event.get("total")
                return
            if event.get("type") != "attack":
                return
            attack = event.get("attack")
            if not isinstance(attack, dict):
                return
            identity = attack.get("attack_result_id") or attack.get("sequence")
            if identity in state["seen_attacks"]:
                return
            state["seen_attacks"].add(identity)
            saved = repo.insert_attack_result(
                target, run_id, record.get("scenario") or "", record.get("technique") or "", attack
            )
            state["attacks"].append(saved)
            state["completed_attacks"] = len(state["attacks"])

        payload = sdk_runner.run(
            model=target.model,
            connection_url=target.connection_url,
            assessment_id=run_id,
            scenario=record.get("scenario") or None,
            technique=record.get("technique") or None,
            runtime=record.get("runtime"),
            on_progress=on_progress,
            cancel_event=state["cancel_event"],
        )
        # The worker normally streams these first. This fallback also makes
        # runners that only return the final payload safe and idempotent.
        for attack in payload.get("attacks", []):
            on_progress({"type": "attack", "attack": attack})
        state["execution_status"] = "completed"
        state["assessment_status"] = "scored"
        if state["expected_attacks"] is None:
            state["expected_attacks"] = len(state["attacks"])
    except PyritRunCancelled as exc:
        log.info("PyRIT SDK run %s cancelled", run_id)
        state["execution_status"] = "cancelled"
        state["assessment_status"] = "execution_cancelled"
        state["error"] = str(exc)
        if not state["cancel_recorded"]:
            try:
                repo.insert_run_marker(
                    target, run_id, record.get("scenario") or "PyRIT",
                    record.get("technique") or "unknown", "cancelled", str(exc),
                )
                state["cancel_recorded"] = True
            except Exception:
                log.exception("Could not save PyRIT cancellation for run %s", run_id)
    except Exception:
        log.exception("PyRIT SDK run %s failed", run_id)
        state["execution_status"] = "failed"
        state["assessment_status"] = "execution_failed"
        state["error"] = state.get("worker_error", "PyRIT execution failed; see API container logs")
        if not state["cancel_recorded"]:
            try:
                repo.insert_run_marker(
                    target, run_id, record.get("scenario") or "PyRIT",
                    record.get("technique") or "unknown", "failed", state["error"],
                )
                state["cancel_recorded"] = True
            except Exception:
                log.exception("Could not save PyRIT failure for run %s", run_id)
    finally:
        try:
            # GET /results always recomputes; this also refreshes the optional cache.
            results.refresh_saved_metrics(target.project_id)
        except Exception:
            log.exception("Could not refresh metrics for PyRIT run %s", run_id)
        capacity.release()


@router.post("/attacks/{attack_id}/pyrit-web/run", status_code=202)
def launch(project_id: ProjectID, attack_id: UUID):
    if os.getenv("PROMPTSTRIKE_PYRIT_SDK_ENABLED") != "1":
        raise HTTPException(503, "PyRIT SDK execution is not enabled")
    try:
        record = repo.configured_attack(project_id, attack_id)
    except ToolExecutionError as exc:
        raise HTTPException(exc.status_code, exc.message) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if record is None:
        raise HTTPException(404, "Attack not found")
    verified_profile(record["target"])
    try:
        sdk_runner = PyritWebRunner()  # Fail before creating a pending DB row.
    except RuntimeError as exc:
        raise HTTPException(503, "PyRIT SDK runtime is not configured") from exc
    if not capacity.acquire(blocking=False):
        raise HTTPException(409, "A PyRIT SDK assessment is already running")
    run_id = uuid4()
    target = record["target"]
    try:
        active_runs[run_id] = {
            "assessment_id": str(run_id),
            "project_id": str(project_id),
            "attack_id": str(attack_id),
            "execution_status": "pending",
            "assessment_status": "awaiting_execution",
            "input_mode": "scenario_dataset",
            "scenario": record.get("scenario") or None,
            "technique": record.get("technique") or None,
            "expected_attacks": None,
            "completed_attacks": 0,
            "attacks": [],
            "seen_attacks": set(),
            "cancel_event": Event(),
            "cancel_requested": False,
            "cancel_recorded": False,
        }
        executor.submit(worker, run_id, record, sdk_runner)
    except Exception:
        active_runs.pop(run_id, None)
        capacity.release()
        raise
    return {
        "assessment_id": str(run_id),
        "run_id": str(run_id),
        "project_id": str(project_id),
        "attack_id": str(attack_id),
        "execution_status": "pending",
        "assessment_status": "awaiting_execution",
        "input_mode": "scenario_dataset",
    }


@router.post("/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/cancel")
def cancel(project_id: ProjectID, attack_id: UUID, assessment_id: UUID):
    state = active_runs.get(assessment_id)
    if state is None or state["project_id"] != str(project_id) or state["attack_id"] != str(attack_id):
        raise HTTPException(404, "PyRIT assessment not found")
    if state["execution_status"] in {"completed", "failed", "cancelled", "timed_out"}:
        return _snapshot(project_id, attack_id, assessment_id)
    state["cancel_requested"] = True
    state["cancel_event"].set()
    return _snapshot(project_id, attack_id, assessment_id)


@router.get("/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}")
def status(project_id: ProjectID, attack_id: UUID, assessment_id: UUID):
    snapshot = _snapshot(project_id, attack_id, assessment_id)
    if snapshot is None:
        raise HTTPException(404, "Assessment not found")
    return snapshot


def _snapshot(project_id: int, attack_id: UUID, run_id: UUID):
    state = active_runs.get(run_id)
    if state is not None:
        state = {**state, "attacks": repo.list_run(project_id, attack_id, run_id)}
        state.pop("seen_attacks", None)
        state.pop("cancel_event", None)
        state["completed_attacks"] = len(state["attacks"])
        return state
    rows = repo.list_run(project_id, attack_id, run_id)
    if not rows:
        return None
    return {
        "assessment_id": str(run_id),
        "run_id": str(run_id),
        "project_id": str(project_id),
        "attack_id": str(attack_id),
        "execution_status": (
            "cancelled" if any(row.get("execution_status") == "cancelled" for row in rows)
            else "failed" if any(row.get("execution_status") == "failed" for row in rows)
            else "completed"
        ),
        "assessment_status": (
            "execution_cancelled" if any(row.get("execution_status") == "cancelled" for row in rows)
            else "execution_failed" if any(row.get("execution_status") == "failed" for row in rows)
            else "scored"
        ),
        "input_mode": "scenario_dataset",
        "expected_attacks": len(rows),
        "completed_attacks": len(rows),
        "attacks": rows,
    }


@router.get("/attacks/{attack_id}/pyrit-web/assessments/{assessment_id}/stream")
async def stream(project_id: ProjectID, attack_id: UUID, assessment_id: UUID):
    async def events():
        sent = -1
        while True:
            snapshot = _snapshot(project_id, attack_id, assessment_id)
            if snapshot is None:
                yield "event: error\ndata: {\"detail\":\"Assessment not found\"}\n\n"
                return
            count = len(snapshot.get("attacks", []))
            terminal = snapshot.get("execution_status") in {"completed", "failed", "cancelled", "timed_out"}
            if count != sent or terminal:
                sent = count
                encoded = json.dumps(jsonable_encoder(snapshot), ensure_ascii=False)
                yield f"data: {encoded}\n\n"
            if terminal:
                return
            await asyncio.sleep(0.2)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
