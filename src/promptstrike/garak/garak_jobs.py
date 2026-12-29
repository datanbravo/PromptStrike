"""One in-process Garak queue; job history lasts only as long as the API process."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread
from uuid import UUID

from .garak_service import GarakError, ScanRequest, ScanResult, read_available_report, save_normalized_report
from .garak_normalizer import report_progress
from .garak_publication import GarakPublisher, PublicationError, publication_state


LOG = logging.getLogger(__name__)


def _now():
    return datetime.now(timezone.utc).isoformat()


class GarakJobs:
    def __init__(self, bridge_factory, *, autostart=True, publisher_factory=None):
        self.bridge_factory = bridge_factory
        self.autostart = autostart
        self.publisher_factory = publisher_factory or GarakPublisher
        self._publications = {}
        self._jobs = {}
        self._credentials = {}
        self._queue = Queue()
        self._lock = Lock()
        self._thread = None

    def enqueue(self, scan_id, project_id, attack_id, target_llm_id, configuration, *, api_key=None):
        row = {"scan_id": str(scan_id), "project_id": str(project_id),
               "attack_id": str(attack_id), "target_llm_id": str(target_llm_id),
               "status": "queued", "cancel_requested": False,
               "configuration": deepcopy(configuration),
               "progress": {"attempts": 0, "evaluations": 0, "completed_probes": 0,
                            "total_probes": len(configuration.get("probes", ())), "percent": None},
               "summary": {}, "error": None, "created_at": _now(),
               "started_at": None, "finished_at": None}
        row.update(results={}, rendering={'html': {'state': 'pending', 'error': None}})
        with self._lock:
            if row["scan_id"] in self._jobs:
                raise ValueError("Scan ID already exists")
            self._jobs[row["scan_id"]] = row
            if api_key:
                self._credentials[row['scan_id']] = api_key
            self._publications[row["scan_id"]] = publication_state()
            self._queue.put(row["scan_id"])
            if self.autostart and (self._thread is None or not self._thread.is_alive()):
                self._thread = Thread(target=self._work, name="garak-scanner", daemon=True)
                self._thread.start()
            return self._snapshot(row)

    def _snapshot(self, row):
        return deepcopy(row) | {"publication": deepcopy(self._publications[row["scan_id"]])}

    def set_publication(self, project_id, scan_id, publication):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            if row is not None and row["project_id"] == str(project_id):
                self._publications[str(scan_id)] = deepcopy(publication)

    def get(self, project_id, scan_id):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            return self._snapshot(row) if row and row["project_id"] == str(project_id) else None

    def list(self, project_id, limit=25, offset=0):
        with self._lock:
            # Dict insertion order breaks ties when the system clock gives two jobs
            # the same timestamp (common on Windows and fast VM submissions).
            rows = [row for row in reversed(tuple(self._jobs.values()))
                    if row["project_id"] == str(project_id)]
            rows.sort(key=lambda row: row["created_at"], reverse=True)
            return [self._snapshot(row) for row in rows[offset:offset + limit]]

    def cancel(self, project_id, scan_id):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            if row is None or row["project_id"] != str(project_id):
                return None
            if row["status"] == "queued":
                self._credentials.pop(row['scan_id'], None)
                row.update(status="canceled", cancel_requested=True, finished_at=_now(), partial=True)
                row['rendering'] = {'html': {'state': 'not_generated', 'error': None}}
                self._publications[row["scan_id"]] = publication_state("no_evidence", partial=True)
            elif row["status"] == "running":
                row["cancel_requested"] = True
            return self._snapshot(row)

    def cancellation_requested(self, scan_id):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            return row is None or row["cancel_requested"]

    def progress(self, scan_id, attempts, evaluations, completed_probes):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            if row and row["status"] == "running":
                progress = row["progress"]
                # Keep the last measured fraction if an interrupted report is truncated.
                completed = max(completed_probes, progress["completed_probes"])
                progress.update(attempts=attempts, evaluations=evaluations, completed_probes=completed,
                                percent=100 * completed // progress["total_probes"] if completed else None)

    def execution_update(self, scan_id, result):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            if row and row['status'] == 'running':
                row['results'] = deepcopy(result.get('snapshot', {}))
                row['rendering'] = deepcopy(result.get('rendering', {}))
                row['summary']['artifacts'] = deepcopy(result.get('output', {}))

    def finish(self, scan_id, status, summary, error, *, partial=None):
        with self._lock:
            row = self._jobs.get(str(scan_id))
            if row is None or row["status"] != "running":
                return None
            partial = status != "finished" if partial is None else partial
            row.update(status=status, summary=deepcopy(summary), error=deepcopy(error),
                       finished_at=_now(), partial=partial)
            self._publications[str(scan_id)] = publication_state("pending", partial=partial)
            return self._snapshot(row)

    def _work(self):
        while True:
            self._run_next(block=True)

    def _run_next(self, *, block=False):
        try:
            scan_id = self._queue.get(block=block)
        except Empty:
            return False
        try:
            with self._lock:
                row = self._jobs[scan_id]
                if row["status"] != "queued":
                    return True
                row.update(status="running", started_at=_now())
                job = deepcopy(row)
            try:
                self._execute(job)
            except Exception as error:
                if scan_id in self._credentials:
                    LOG.error('Unexpected authenticated Garak scan failure for %s (%s)', scan_id, type(error).__name__)
                else:
                    LOG.exception("Unexpected Garak scan failure for %s", scan_id)
                self.finish(scan_id, "failed", {"warnings": ["Scan failed unexpectedly."]},
                            {"code": "runtime_error", "message": "Garak scan failed unexpectedly."})
                publication = publication_state("failed", partial=True)
                publication["error"] = {"code": "terminal_evidence_unavailable",
                                        "message": "Scan failed before terminal evidence could be prepared."}
                self.set_publication(row["project_id"], scan_id, publication)
            return True
        finally:
            with self._lock:
                self._credentials.pop(scan_id, None)
            self._queue.task_done()

    def _save_failure(self, job, scans, error):
        folder = Path(scans.output_dir) / UUID(job["scan_id"]).hex
        folder.mkdir(parents=True, exist_ok=True)
        result = ScanResult(
            scan_id=UUID(job["scan_id"]).hex, project_id=job["project_id"],
            target_id=job["target_llm_id"], model=job["configuration"].get("model", ""),
            probes=job["configuration"]["probes"], attack_id=job["attack_id"],
            status="error", started_at=job["started_at"], finished_at=_now(),
            profile=job['configuration'].get('profile', 'standard'),
            prompt_cap=job['configuration'].get('prompt_cap', 256),
            error=error, inference=job["configuration"].get("inference", {}),
            output={"report": "scan.report.jsonl", "stdout": "stdout.log", "stderr": "stderr.log"})
        save_normalized_report(folder, result)
        (folder / "status.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
        return json.loads((folder / result.output["normalized"]).read_text(encoding="utf-8"))["summary"]

    def _execute(self, job):
        scan_id = job["scan_id"]
        config = job["configuration"]
        bridge = self.bridge_factory()
        try:
            _, target = bridge.resolve_attack(int(job["project_id"]), UUID(job["attack_id"]))
            if (target.target_id != job["target_llm_id"] or
                    target.model != config["requested_model"] or target.base_url != config["target_url"]):
                raise GarakError("target_changed", "The saved Attack target changed after scan submission.")
            request = ScanRequest(job["project_id"], target.target_id,
                                  tuple(config["probes"]), config["generations"],
                                  config["max_tokens"], config["temperature"],
                                  config["timeout_seconds"], config.get('profile', 'standard'))
            result = bridge.scans.execute(
                request, target, scan_id=UUID(scan_id).hex, attack_id=job["attack_id"],
                should_cancel=lambda: self.cancellation_requested(scan_id),
                on_progress=lambda attempts, evaluated, completed: self.progress(scan_id, attempts, evaluated, completed),
                on_update=lambda result: self.execution_update(scan_id, result),
                configuration=config, **({'api_key': self._credentials[scan_id]} if scan_id in self._credentials else {}))
            folder = Path(bridge.scans.output_dir) / UUID(scan_id).hex
            if not result.snapshot:
                records, _ = read_available_report(folder / "scan.report.jsonl")
                self.progress(scan_id, *report_progress(records, request.probes))
            artifact = json.loads((folder / result.output["normalized"]).read_text(encoding="utf-8"))
            summary = artifact["summary"] | {"artifacts": result.output}
            status = {"finished": "finished", "canceled": "canceled"}.get(result.status, "failed")
            self.finish(scan_id, status, summary, result.error, partial=artifact["execution"]["partial"])
        except (GarakError, OSError, KeyError, ValueError) as exc:
            error = {"code": exc.code if isinstance(exc, GarakError) else "worker_error",
                     "message": str(exc) if isinstance(exc, GarakError) else "Garak could not complete the scan."}
            try:
                summary = self._save_failure(job, bridge.scans, error)
            except OSError:
                LOG.exception("Could not save Garak failure artifact for %s", scan_id)
                summary = {"warnings": ["Normalized artifact could not be saved."],
                           "artifacts": {"report": "scan.report.jsonl", "stdout": "stdout.log",
                                         "stderr": "stderr.log"}}
            self.finish(scan_id, "failed", summary, error)
        self._publish_terminal(job, bridge.scans.output_dir)

    def _publish_terminal(self, job, output_dir):
        # Execution has already finished; persistence errors must not overwrite it.
        current = self.get(job["project_id"], job["scan_id"])
        try:
            result = self.publisher_factory(output_dir).publish(
                int(job["project_id"]), job["scan_id"],
                on_update=lambda state: self.set_publication(job["project_id"], job["scan_id"], state))
        except Exception as error:
            if isinstance(error, PublicationError) and error.code == "publication_busy":
                return
            LOG.warning("Garak publication failed for %s: %s", job["scan_id"], type(error).__name__)
            result = publication_state("failed", partial=current["status"] != "finished")
            result.update(retryable=not isinstance(error, PublicationError),
                          error={"code": error.code if isinstance(error, PublicationError) else "publication_unavailable",
                                 "message": "Scan execution ended; evidence publication could not complete."})
            if isinstance(error, PublicationError) and error.publication is not None:
                result = error.publication
        self.set_publication(job["project_id"], job["scan_id"], result)
