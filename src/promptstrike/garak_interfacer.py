"""C5 adapts the published Garak service to C4 without replacing its scanner."""
import os
from pathlib import Path
from threading import Lock

from .exploitation_tools_prompter import ExploitationToolsPrompter, ToolExecutionError, ToolExecutionResult


# One synchronous scan at a time through C5. Garak's own job queue has a separate worker.
scan_lock = Lock()


class GarakInterfacer(ExploitationToolsPrompter):
    tool_name = "garak"
    supported_flags = frozenset({"probes", "generations", "max_tokens", "temperature", "timeout_seconds"})

    def __init__(self, service=None):
        super().__init__()
        if service is None:
            from .garak.garak_service import GarakService
            service = GarakService.from_environment(Path(os.getenv("GARAK_OUTPUT_DIR", "garak-results")))
        self.service = service

    def _request(self, target, flags):
        from .garak.garak_service import ScanRequest
        return ScanRequest(str(target.project_id), str(target.llm_id),
                           tuple(flags.get("probes", ["encoding.InjectBase64"])),
                           flags.get('generations'), flags.get('max_tokens'),
                           flags.get('temperature'), flags.get('timeout_seconds'))

    def _validate_flags(self, flags):
        from .garak.garak_service import GarakError, ScanRequest
        probes = flags.get("probes", ["encoding.InjectBase64"])
        if not isinstance(probes, list) or any(not isinstance(probe, str) for probe in probes):
            raise ToolExecutionError("invalid_settings", "Garak probes must be a list of supported probe names.")
        flags["probes"] = list(dict.fromkeys(probes))
        try:
            ScanRequest("project", "target", tuple(flags["probes"]),
                        flags.get('generations'), flags.get('max_tokens'),
                        flags.get('temperature'), flags.get('timeout_seconds')).validate()
        except GarakError as error:
            raise ToolExecutionError(error.code, str(error)) from None

    def _connect(self, target, flags):
        from .garak.garak_connections import ConnectionError, normalize_url
        try:
            normalize_url(target.connection_url)
        except ConnectionError as error:
            raise ToolExecutionError(error.code, str(error), 409) from None
        from .garak.garak_service import GarakError
        try:
            self.service.verify_runtime()
        except GarakError as error:
            raise ToolExecutionError(error.code, str(error), 503) from None

    def _execute(self, target, prompt, flags):
        from .garak.garak_service import AuthorizedTarget as GarakTarget, GarakError
        approved = GarakTarget(str(target.project_id), str(target.llm_id), target.model, target.connection_url)
        if not scan_lock.acquire(blocking=False):
            raise ToolExecutionError("scanner_busy", "A Garak scan is already running.", 429)
        try:
            try:
                scan = self.service.execute(
                    self._request(target, flags), approved,
                    attack_id=str(target.attack_id) if target.attack_id is not None else None,
                ).to_dict()
            except GarakError as error:
                raise ToolExecutionError(error.code, str(error), 503) from None
        finally:
            scan_lock.release()
        if scan.get("status") == "finished":
            return ToolExecutionResult("completed", tool_result={"tool": "garak", "scan": scan},
                                       requires_verified_import=True)
        error = scan.get("error") or {"code": "execution_failed", "message": "Garak did not complete the scan."}
        status = "timed_out" if error.get("code") in {"target_timeout", "scan_timeout"} else "failed"
        return ToolExecutionResult(status, error=error, tool_result={"tool": "garak", "scan": scan})
