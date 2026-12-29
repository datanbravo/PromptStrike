"""Publish terminal Garak evidence through the shared assessment repository."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from threading import Lock
from uuid import UUID, uuid5

from psycopg import Error as DatabaseError

from promptstrike.api.assessment_repository import AssessmentRepository, AssessmentBatchConflict
from promptstrike.api.attack_repository import AttackRepository
from promptstrike.api.project_manager import ProjectManager

from .garak_normalizer import FORMAT
from .garak_verdicts import initial_verdicts


_locks = {}
_locks_guard = Lock()
MANIFEST = "scan.publication-manifest.json"
RECEIPT = "scan.publication.json"


class PublicationError(RuntimeError):
    def __init__(self, code, message, status_code=409):
        super().__init__(message)
        self.code, self.status_code = code, status_code
        self.publication = None


def publication_state(state="not_ready", *, partial=False):
    return {"state": state, "partial": partial, "eligible_count": 0,
            "saved_count": 0, "skipped_count": 0, "assessment_ids": [],
            "retryable": False, "error": None}


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             allow_nan=False).encode("utf-8")).hexdigest()


def _scan_lock(output_dir, scan_id):
    key = (str(output_dir), str(UUID(str(scan_id))))
    with _locks_guard:
        return _locks.setdefault(key, Lock())


def _receipt(folder, identity):
    receipt = _read(folder, RECEIPT)
    state = receipt.get("publication")
    if receipt.get("identity") != identity:
        raise PublicationError("manifest_conflict", "Publication receipt has a different scan identity.")
    if (not isinstance(state, dict) or
            set(state) != set(publication_state()) or
            state.get("state") not in {"pending", "publishing", "saved", "failed", "no_evidence"} or
            type(state.get("partial")) is not bool or type(state.get("retryable")) is not bool or
            not isinstance(state.get("assessment_ids"), list) or
            any(type(state.get(key)) is not int or state[key] < 0
                for key in ("saved_count", "eligible_count", "skipped_count")) or
            state["saved_count"] != len(state["assessment_ids"]) or
            state["saved_count"] > state["eligible_count"]):
        raise PublicationError("invalid_artifact", "Publication receipt has invalid state, counts or IDs.")
    error = state["error"]
    if (error is not None and (not isinstance(error, dict) or
            not isinstance(error.get("code"), str) or not isinstance(error.get("message"), str))):
        raise PublicationError("invalid_artifact", "Publication receipt has invalid error metadata.")
    try:
        ids = [str(UUID(value)) for value in state["assessment_ids"]]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate IDs")
    except (ValueError, TypeError, AttributeError):
        raise PublicationError("invalid_artifact", "Publication receipt has invalid assessment IDs.") from None
    return receipt


def _read(folder, name):
    path = folder / name
    if path.is_symlink():
        raise PublicationError("invalid_artifact", "Publication artifacts must be regular files.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PublicationError("artifact_not_found", "Required scan artifact is missing.", 404) from None
    except (ValueError, UnicodeError):
        raise PublicationError("invalid_artifact", "Scan artifact contains invalid JSON.") from None
    if not isinstance(value, dict):
        raise PublicationError("invalid_artifact", "Scan artifact must contain an object.")
    return value


def _write(folder, name, value):
    if (folder / name).is_symlink():
        raise PublicationError("invalid_artifact", "Publication artifacts must be regular files.")
    descriptor, temporary = tempfile.mkstemp(prefix=".publication-", dir=folder)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
        os.replace(temporary, folder / name)
    finally:
        Path(temporary).unlink(missing_ok=True)


class GarakPublisher:
    def __init__(self, output_dir, *, projects=None, attacks=None, assessments=None):
        self.output_dir = Path(output_dir).resolve()
        self.projects = projects if projects is not None else ProjectManager()
        self.attacks = attacks if attacks is not None else AttackRepository()
        self.assessments = assessments if assessments is not None else AssessmentRepository()

    def _context(self, project_id, scan_id):
        if type(project_id) is not int or not 0 < project_id <= 9223372036854775807:
            raise PublicationError("invalid_project", "Invalid project ID.", 404)
        scan_id = UUID(str(scan_id))
        folder = self.output_dir / scan_id.hex
        if folder.is_symlink() or folder.resolve().parent != self.output_dir:
            raise PublicationError("invalid_artifact", "Invalid scan artifact directory.")
        run = _read(folder, "status.json")
        try:
            identity = {"project_id": str(project_id), "scan_id": str(scan_id),
                        "attack_id": str(UUID(run["attack_id"])),
                        "target_llm_id": str(UUID(run["target_id"]))}
            if str(run["project_id"]) != str(project_id) or UUID(run["scan_id"]) != scan_id:
                raise PublicationError("scan_not_found", "Scan not found in this project.", 404)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise PublicationError("invalid_identity", "Scan artifacts lack a valid saved Attack and target identity.") from None
        if run.get("status") not in {"finished", "error", "canceled"} or not run.get("finished_at"):
            raise PublicationError("scan_not_terminal", "Only terminal scan evidence can be published.")
        return folder, run, identity

    def _ownership(self, identity):
        pid = int(identity["project_id"])
        project = self.projects.get_project(pid)
        attack = self.attacks.get_attack(pid, identity["attack_id"])
        if project is None or attack is None or attack.get_project_id() != pid:
            raise PublicationError("scan_not_found", "Scan ownership could not be verified.", 404)
        settings = attack.get_configuration()
        if (settings.get_method() != "garak" or
                UUID(settings.get_target_llm()) != UUID(identity["target_llm_id"])):
            raise PublicationError("target_changed", "The saved Garak Attack target has changed.")
        if not any(str(row["llm_id"]) == identity["target_llm_id"] for row in project.get("llms", [])):
            raise PublicationError("target_not_found", "Original target is no longer linked to this project.", 404)

    def artifact_context(self, project_id, scan_id, job=None):
        """Authorize reads without publication, model connectivity or job recovery."""
        if job is None:
            folder, run, identity = self._context(project_id, scan_id)
        else:
            if str(job['project_id']) != str(project_id) or UUID(job['scan_id']) != UUID(str(scan_id)):
                raise PublicationError('scan_not_found', 'Scan not found in this project.', 404)
            identity = {'project_id': str(project_id), 'scan_id': str(UUID(str(scan_id))),
                        'attack_id': str(UUID(job['attack_id'])), 'target_llm_id': str(UUID(job['target_llm_id']))}
            folder = self.output_dir / UUID(str(scan_id)).hex
            run = job
        self._ownership(identity)
        return folder, run

    def _manifest(self, folder, run, identity):
        if (folder / MANIFEST).exists():
            return self._load_manifest(folder, identity)
        manifest = self._build_manifest(folder, run, identity)
        _write(folder, MANIFEST, manifest)
        return manifest

    def _load_manifest(self, folder, identity):
        manifest = _read(folder, MANIFEST)
        fingerprint = manifest.pop("sha256", None)
        if (manifest.get("identity") != identity or manifest.get("version") != 1 or
                type(manifest.get("partial")) is not bool or not isinstance(manifest.get("rows"), list) or
                type(manifest.get("skipped_count")) is not int or manifest["skipped_count"] < 0 or
                fingerprint != _digest(manifest)):
            raise PublicationError("manifest_conflict", "The frozen publication manifest is invalid.")
        return manifest | {"sha256": fingerprint}

    def _build_manifest(self, folder, run, identity):
        artifact = _read(folder, "scan.normalized.json")
        source = artifact.get("identity", {})
        try:
            matches = (source.get("tool") == "garak" and artifact.get("format") == FORMAT and
                       str(source["project_id"]) == identity["project_id"] and
                       UUID(source["scan_id"]) == UUID(identity["scan_id"]) and
                       UUID(source["attack_id"]) == UUID(identity["attack_id"]) and
                       UUID(source["target_llm_id"]) == UUID(identity["target_llm_id"]) and
                       artifact["execution"]["status"] == run["status"])
        except (KeyError, TypeError, ValueError, AttributeError):
            matches = False
        if not matches:
            raise PublicationError("invalid_identity", "Normalized evidence does not match the saved scan.")
        execution = artifact["execution"]
        if type(execution.get("partial")) is not bool:
            raise PublicationError("invalid_artifact", "Normalized partial status must be Boolean.")
        rows, skipped, seen = [], 0, set()
        status = {"finished": "completed", "canceled": "cancelled", "error": "failed"}[run["status"]]
        if (run.get("error") or {}).get("code") in {"scan_timeout", "target_timeout"}:
            status = "timed_out"
        evidence = artifact.get("evidence")
        if not isinstance(evidence, list):
            raise PublicationError("invalid_artifact", "Normalized evidence must be a list.")
        for item in evidence:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in seen:
                raise PublicationError("invalid_artifact", "Evidence identities must be unique text values.")
            seen.add(item["id"])
            prompt, response = item.get("utilized_prompt"), item.get("generated_response")
            if not isinstance(prompt, str) or not prompt.strip():
                skipped += 1
                continue
            rows.append({"project_id": int(identity["project_id"]), "attack_id": identity["attack_id"],
                         "llm_id": identity["target_llm_id"], "utilized_prompt": prompt,
                         "assessment_output": response, "execution_status": status,
                         "attack_success": None, "severity": None,
                         "tool_result": {"tool": "garak", "scan_id": identity["scan_id"],
                             "evidence_id": item["id"], "attempt_id": item.get("attempt_id"),
                             "output_index": item.get("output_index"), "probe": item.get("probe"),
                             "detector_scores": item.get("detector_scores", {}),
                             "tool_version": source.get("tool_version"), "partial": execution["partial"],
                             "model": run.get("model"), "prompt_cap": run.get("prompt_cap"),
                             "scan_status": run["status"], "error": run.get("error"),
                             "effective_settings": execution.get("effective_settings"),
                             'rendering': run.get('rendering', {}),
                             "started_at": run.get("started_at"), "finished_at": run["finished_at"],
                             "artifacts": dict(run.get("output") or {}),
                             "summary": artifact.get("summary", {})}})
        verdicts = initial_verdicts(artifact, folder / "scan.hitlog.jsonl") if status == "completed" else {}
        for row in rows:
            tool = row["tool_result"]
            initial = verdicts.get(tool["evidence_id"])
            if initial is not None:
                row["attack_success"] = initial["attack_success"]
                row["severity"] = initial["severity"]
                tool.update(initial_verdict=initial, verdict_source="garak")
        rows.sort(key=lambda row: row["tool_result"]["evidence_id"])
        partial = execution["partial"] or skipped > 0
        manifest = {"version": 1, "identity": identity, "partial": partial,
                    "skipped_count": skipped, "rows": rows}
        manifest["sha256"] = _digest(manifest)
        return manifest

    def status(self, project_id, scan_id):
        """Read terminal publication artifacts without restoring jobs or writing files."""
        folder, run, identity = self._context(project_id, scan_id)
        self._ownership(identity)
        manifest = (self._load_manifest(folder, identity) if (folder / MANIFEST).exists()
                    else self._build_manifest(folder, run, identity))
        state = publication_state("failed", partial=manifest["partial"])
        state.update(eligible_count=len(manifest["rows"]), skipped_count=manifest["skipped_count"],
                     retryable=True, error={"code": "publication_not_recorded",
                                           "message": "Terminal evidence is available. Retry publication explicitly."})
        if (folder / RECEIPT).exists():
            receipt = _receipt(folder, identity)
            if (receipt.get("manifest_sha256") not in {None, manifest["sha256"]} or
                    (receipt["publication"]["saved_count"] and receipt.get("manifest_sha256") is None)):
                raise PublicationError("manifest_conflict", "Publication receipt does not match the manifest.")
            state.update(receipt["publication"])
            state.update(partial=manifest["partial"], eligible_count=len(manifest["rows"]),
                         skipped_count=manifest["skipped_count"])
            if state["saved_count"] > state["eligible_count"]:
                raise PublicationError("invalid_artifact", "Publication counts exceed the frozen evidence.")
            if state["state"] == "saved" and state["saved_count"] != state["eligible_count"]:
                raise PublicationError("invalid_artifact", "Saved publication is incomplete.")
            if state["state"] == "no_evidence" and state["eligible_count"]:
                raise PublicationError("invalid_artifact", "Publication state conflicts with eligible evidence.")
            if state["state"] in {"pending", "publishing"} and not _scan_lock(self.output_dir, scan_id).locked():
                state.update(state="failed", retryable=True,
                             error={"code": "publication_interrupted",
                                    "message": "Publication was interrupted. Retry saving without rerunning Garak."})
        return deepcopy(state)

    def publish(self, project_id, scan_id, *, on_update=None):
        """Explicit or worker-triggered save; never executes Garak or contacts Ollama."""
        lock = _scan_lock(self.output_dir, scan_id)
        if not lock.acquire(blocking=False):
            raise PublicationError("publication_busy", "Publication is already running.")
        try:
            return self._publish(project_id, scan_id, on_update)
        finally:
            lock.release()

    def _publish(self, project_id, scan_id, on_update):
        folder, run, identity = self._context(project_id, scan_id)
        state = publication_state("pending", partial=run["status"] != "finished")
        manifest = None
        previous_hash = None
        owned = False

        def receipt():
            _write(folder, RECEIPT, {"identity": identity,
                                    "manifest_sha256": manifest["sha256"] if manifest else previous_hash,
                                    "publication": state})
            if on_update is not None:
                on_update(deepcopy(state))

        try:
            if (folder / RECEIPT).exists():
                previous = _receipt(folder, identity)
                previous_hash = previous.get("manifest_sha256")
                state.update(previous["publication"])
                state.update(state="pending", retryable=False, error=None)
            self._ownership(identity)
            owned = True
            manifest = self._manifest(folder, run, identity)
            if previous_hash not in {None, manifest["sha256"]}:
                raise PublicationError("manifest_conflict", "Publication receipt does not match the manifest.")
            state.update(partial=manifest["partial"], eligible_count=len(manifest["rows"]),
                         skipped_count=manifest["skipped_count"])
            state["state"] = "publishing" if manifest["rows"] else "no_evidence"
            receipt()
            for offset in range(0, len(manifest["rows"]), 100):
                self._ownership(identity)
                batch = deepcopy(manifest["rows"][offset:offset + 100])
                for row in batch:
                    row["attack_id"], row["llm_id"] = UUID(row["attack_id"]), UUID(row["llm_id"])
                saved = self.assessments.insert_verified_batch(
                    project_id=project_id, attack_id=UUID(identity["attack_id"]),
                    llm_id=UUID(identity["target_llm_id"]),
                    batch_id=uuid5(UUID(identity["scan_id"]), f"garak-publication-v1:{offset // 100}"),
                    assessments=batch)
                for row in saved:
                    value = str(row["assessment_id"])
                    if value not in state["assessment_ids"]:
                        state["assessment_ids"].append(value)
                state["saved_count"] = len(state["assessment_ids"])
                receipt()
            state["state"] = "saved" if manifest["rows"] else "no_evidence"
            receipt()
        except PublicationError as error:
            state.update(state="failed", retryable=False,
                         error={"code": error.code, "message": str(error)})
            error.publication = deepcopy(state)
            if owned:
                try:
                    receipt()
                except (OSError, PublicationError):
                    pass
            raise
        except (DatabaseError, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
            conflict = isinstance(error, AssessmentBatchConflict)
            retryable = not isinstance(error, (ValueError, KeyError, TypeError))
            code = "publication_conflict" if conflict else "storage_unavailable" if retryable else "invalid_evidence"
            state.update(state="failed", retryable=retryable,
                         error={"code": code, "message": "Garak evidence could not be published."
                                " Retry saving without rerunning the scan." if retryable else
                                "Garak evidence or its publication batch requires review."})
            try:
                receipt()
            except (OSError, PublicationError):
                pass
        return deepcopy(state)
