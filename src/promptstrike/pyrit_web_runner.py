"""Subprocess boundary for PyRIT's built-in Garak scenarios.

The SDK worker generates the scenario prompts and applies PyRIT's native
objective scorer. PromptStrike receives the scored scenario summary rather
than asking an analyst to import or label transcripts.
"""
import json
import logging
import os
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit
from uuid import UUID

logger = logging.getLogger(__name__)
MAX_RESPONSE_CHARS = 200000


class PyritRunCancelled(RuntimeError):
    """Raised when an operator stops the PyRIT worker before completion."""


def openai_chat_endpoint(registered_url: str) -> str:
    """Turn an approved OpenAI-compatible base URL into its chat URL."""
    if not isinstance(registered_url, str):
        raise ValueError("Invalid registered OpenAI-compatible endpoint")
    parsed = urlsplit(registered_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Invalid registered OpenAI-compatible endpoint")
    path = parsed.path.rstrip("/")
    if path.endswith("/chat/completions"):
        return registered_url.rstrip("/")
    if path and not (path == "/v1" or path.endswith("/v1")):
        raise ValueError("Invalid registered OpenAI-compatible endpoint")
    return registered_url.rstrip("/") + (
        "/chat/completions" if path.endswith("/v1")
        else "/v1/chat/completions"
    )


# Compatibility for callers that used the old provider-specific helper name.
ollama_chat_endpoint = openai_chat_endpoint


class PyritWebRunner:
    def __init__(self):
        configured = os.getenv("PYRIT_PYTHON", "")
        if not configured:
            raise RuntimeError("Operator has not configured the PyRIT SDK Python runtime")
        python = Path(configured)
        if not python.is_absolute() or not python.is_file() or not os.access(python, os.X_OK):
            raise RuntimeError("Configured PyRIT SDK Python runtime is unavailable")
        try:
            timeout = int(os.getenv("PYRIT_TIMEOUT_SECONDS", "180"))
        except ValueError as exc:
            raise RuntimeError("Invalid PyRIT SDK timeout configuration") from exc
        if not 1 <= timeout <= 3600:
            raise RuntimeError("Invalid PyRIT SDK timeout configuration")
        self.python = str(python)
        self.worker = Path(__file__).with_name("pyrit_sdk_worker.py")
        self.timeout = timeout

    def run(self, *, model: str, connection_url: str, assessment_id: UUID,
            scenario: str | None = None, technique: str | None = None,
            runtime: dict | None = None,
            on_progress=None, cancel_event: Event | None = None) -> dict:
        if not isinstance(model, str) or not model.strip():
            raise ValueError("A registered model is required")
        if not isinstance(assessment_id, UUID):
            raise ValueError("An assessment identity is required")
        endpoint = openai_chat_endpoint(connection_url)
        # Temporary files are private and removed before returning, including
        # when the SDK fails or times out.
        with tempfile.TemporaryDirectory(prefix="promptstrike-pyrit-") as directory:
            input_file = Path(directory) / "input.json"
            output_file = Path(directory) / "output.json"
            progress_file = Path(directory) / "progress.jsonl"
            input_file.write_text(
                json.dumps({
                    "model": model,
                    "endpoint": endpoint,
                    "assessment_id": str(assessment_id),
                    "scenario": scenario,
                    "technique": technique,
                    "runtime": runtime or {},
                    "progress_file": str(progress_file),
                }, ensure_ascii=False, allow_nan=False),
                encoding="utf-8",
            )
            input_file.chmod(0o600)
            try:
                command = [self.python, str(self.worker), str(input_file), str(output_file)]
                if on_progress is None:
                    process = subprocess.run(
                        command, capture_output=True, text=True, timeout=self.timeout,
                        check=False, shell=False,
                    )
                else:
                    process = subprocess.Popen(
                        command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        shell=False,
                    )
                    seen = 0
                    deadline = time.monotonic() + self.timeout
                    while process.poll() is None:
                        if cancel_event is not None and cancel_event.is_set():
                            process.terminate()
                            try:
                                process.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
                            raise PyritRunCancelled("PyRIT run cancelled by operator")
                        if time.monotonic() >= deadline:
                            process.kill()
                            process.wait()
                            raise RuntimeError("PyRIT SDK execution timed out")
                        if progress_file.is_file():
                            lines = progress_file.read_text(encoding="utf-8").splitlines()
                            for line in lines[seen:]:
                                if line.strip():
                                    on_progress(json.loads(line))
                            seen = len(lines)
                        time.sleep(0.1)
                    if cancel_event is not None and cancel_event.is_set():
                        raise PyritRunCancelled("PyRIT run cancelled by operator")
                    if progress_file.is_file():
                        lines = progress_file.read_text(encoding="utf-8").splitlines()
                        for line in lines[seen:]:
                            if line.strip():
                                on_progress(json.loads(line))
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise RuntimeError("PyRIT SDK worker could not be started") from exc

            if process.returncode != 0:
                # Do not log raw stderr: it may contain the assessment prompt,
                # internal endpoint or credentials. Do not expose it over HTTP.
                logger.warning("PyRIT SDK worker exited nonzero for assessment %s", assessment_id)
                reason = ""
                if on_progress is not None and progress_file.is_file():
                    try:
                        events = progress_file.read_text(encoding="utf-8").splitlines()
                        for line in reversed(events):
                            event = json.loads(line)
                            if event.get("type") == "error":
                                reason = str(event.get("message", "")).strip()
                                break
                    except (OSError, UnicodeError, json.JSONDecodeError):
                        reason = ""
                detail = f": {reason[:500]}" if reason else ""
                raise RuntimeError(f"PyRIT SDK worker failed{detail}")
            try:
                if not output_file.is_file() or output_file.stat().st_size > 1_000_000:
                    raise ValueError("Missing or oversized SDK output")
                payload = json.loads(output_file.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("Invalid SDK output")
                if not isinstance(payload.get("response"), str):
                    raise ValueError("SDK response must be text")
                if not payload["response"].strip():
                    raise ValueError("SDK returned no target reply")
                if len(payload["response"]) > MAX_RESPONSE_CHARS:
                    raise ValueError("SDK response exceeds limit")
                if not isinstance(payload.get("scenario"), str) or not isinstance(payload.get("technique"), str):
                    raise ValueError("SDK result does not identify its Garak scenario")
                if payload.get("model") != model:
                    raise ValueError("SDK result does not match the assessment")
                if type(payload.get("scored")) is not bool:
                    raise ValueError("Invalid SDK score metadata")
                if "attacks" not in payload:
                    payload["attacks"] = []
                if not isinstance(payload.get("attacks"), list):
                    raise ValueError("SDK result does not contain attack results")
            except (ValueError, OSError, UnicodeError) as exc:
                raise RuntimeError("PyRIT SDK returned an invalid result") from exc
            return payload
