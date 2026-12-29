"""Bounded PyRIT CLI runner for an operator-provisioned backend."""

import re
import shutil
import subprocess
import threading
import os
from dataclasses import dataclass
from uuid import UUID

from .pyrit_config import PyritModelProfile, PyritScanConfig, configure_pyrit_execution

_RESULT_ID = re.compile(
    r"(?:scenario[_ ]result[_ ]id|scenario result)\s*[:=#]\s*"
    r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?![\w-])",
    re.IGNORECASE,
)
_SCAN_GATE = threading.BoundedSemaphore(value=1)


class PyritBusyError(RuntimeError):
    pass


@dataclass(frozen=True)
class PyritRunResult:
    command: tuple[str, ...]
    return_code: int
    output: str
    scenario_result_id: UUID | None


class PyritRunner:
    def __init__(self, executable="pyrit_scan", timeout_seconds=180):
        # The executable is operator-controlled; never take it from an HTTP request.
        if (not isinstance(executable, str) or not executable
                or "/" in executable or "\\" in executable):
            raise ValueError("Invalid PyRIT executable")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 3600:
            raise ValueError("Invalid scanner timeout")
        self.executable = executable
        self.timeout_seconds = timeout_seconds

    def build_command(self, config: PyritScanConfig) -> list[str]:
        if not isinstance(config, PyritScanConfig):
            raise ValueError("PyRIT scan configuration is required")
        return [self.executable, config.scenario, *configure_pyrit_execution(config)]

    def run(self, config: PyritScanConfig, profile: PyritModelProfile | None = None) -> PyritRunResult:
        if not _SCAN_GATE.acquire(blocking=False):
            raise PyritBusyError("A PyRIT scan is already running")
        try:
            return self._run(config, profile)
        finally:
            _SCAN_GATE.release()

    def _run(self, config: PyritScanConfig, profile: PyritModelProfile | None = None) -> PyritRunResult:
        if shutil.which(self.executable) is None:
            raise RuntimeError("PyRIT scanner is not installed in this runtime")
        command = self.build_command(config)
        environment = None
        if profile is not None:
            environment = os.environ.copy()
            environment.update({
                "PYRIT_ACTIVE_LLM_ID": str(profile.llm_id),
                "PYRIT_ACTIVE_MODEL": profile.model,
                "PYRIT_ACTIVE_ENDPOINT": profile.connection_url,
            })
            if profile.backend_config_file is not None:
                environment["PYRIT_BACKEND_CONFIG_FILE"] = str(profile.backend_config_file)
        try:
            kwargs = {
                "capture_output": True, "text": True, "shell": False,
                "timeout": self.timeout_seconds, "check": False,
            }
            if environment is not None:
                kwargs["env"] = environment
            process = subprocess.run(command, **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("PyRIT scan timed out") from exc
        except OSError as exc:
            raise RuntimeError("Could not start PyRIT scanner") from exc
        except UnicodeError as exc:
            raise RuntimeError("PyRIT scanner returned invalid text output") from exc
        output = ((process.stdout or "") + "\n" + (process.stderr or "")).strip()
        if process.returncode:
            # Do not reflect scanner stdout/stderr back to HTTP clients.
            raise RuntimeError("PyRIT scan failed; see operator-side logs")
        match = _RESULT_ID.search(output)
        result_id = UUID(match.group(1)) if match else None
        return PyritRunResult(tuple(command), process.returncode, output, result_id)
