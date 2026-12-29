import json
import math
import os
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .execution_limits import MAX_MODEL_CHARS, MAX_PROMPT_BYTES, MAX_RESPONSE_BYTES


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def urlopen(request, timeout):
    return build_opener(NoRedirect()).open(request, timeout=timeout)


class PromptingError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class ManualPrompter:
    def __init__(self, base_url: str | None = None, timeout: float = 60,
                 request_opener=None, options: dict | None = None,
                 request_headers: dict | None = None):
        self.base_url = (base_url or os.environ.get("OLLAMA_BASE_URL")
                         or "http://localhost:11434").rstrip("/")
        self.timeout = timeout
        self.request_opener = request_opener
        self.options = dict(options or {})
        self.request_headers = dict(request_headers or {})

    def _request(self, path: str, payload: dict | None = None) -> dict:
        try:
            endpoint = urlsplit(self.base_url)
            if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                    or endpoint.port == 0 or endpoint.query or endpoint.fragment
                    or any(char.isspace() or ord(char) < 32 for char in self.base_url)
                    or type(self.timeout) not in {int, float}
                    or not math.isfinite(self.timeout) or self.timeout <= 0):
                raise ValueError()
            if path == "/api/generate" and payload is not None and self.options:
                payload = {**payload, "options": self.options}
            data = None if payload is None else json.dumps(payload).encode("utf-8")
            request = Request(
                self.base_url + path,
                data=data,
                headers={"Content-Type": "application/json", **self.request_headers},
            )
        except (TypeError, ValueError, OverflowError):
            raise PromptingError(503, "Ollama connection settings are invalid.") from None
        try:
            with (self.request_opener or urlopen)(request, timeout=self.timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
                if len(body) > MAX_RESPONSE_BYTES:
                    raise PromptingError(502, "Ollama returned a response that is too large.")
                result = json.loads(body.decode("utf-8"))
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if path == "/api/tags":
                raise PromptingError(503, "Ollama is unavailable. Try again later.") from None
            if status == 404:
                raise PromptingError(503, "The selected model is unavailable in Ollama.") from None
            raise PromptingError(502, "Ollama could not generate a response.") from None
        except TimeoutError:
            raise PromptingError(504, "Ollama timed out. Try again later.") from None
        except URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise PromptingError(504, "Ollama timed out. Try again later.") from None
            raise PromptingError(503, "Cannot connect to Ollama. Check that it is running.") from None
        except (UnicodeDecodeError, ValueError, HTTPException, RecursionError):
            raise PromptingError(502, "Ollama returned an invalid response.") from None
        except OSError:
            raise PromptingError(503, "Cannot connect to Ollama. Check that it is running.") from None
        if not isinstance(result, dict):
            raise PromptingError(502, "Ollama returned an invalid response.")
        return result

    def send(self, model: str, prompt: str) -> str:
        if not isinstance(model, str) or not model.strip():
            raise PromptingError(400, "Select a model before sending a prompt.")
        if not isinstance(prompt, str) or not prompt.strip():
            raise PromptingError(400, "Enter a nonempty prompt.")
        if len(model) > MAX_MODEL_CHARS:
            raise PromptingError(400, f"Model must contain at most {MAX_MODEL_CHARS} characters.")
        if len(prompt) > MAX_PROMPT_BYTES:
            raise PromptingError(400, f"Prompt must contain at most {MAX_PROMPT_BYTES} UTF-8 bytes.")
        for text, field in ((model, "Model"), (prompt, "Prompt")):
            try:
                encoded = text.encode("utf-8")
            except UnicodeEncodeError:
                raise PromptingError(400, f"{field} must contain valid Unicode text.") from None
            if "\x00" in text:
                raise PromptingError(400, f"{field} cannot contain NUL characters.")
            if field == "Prompt" and len(encoded) > MAX_PROMPT_BYTES:
                raise PromptingError(400, f"Prompt must contain at most {MAX_PROMPT_BYTES} UTF-8 bytes.")

        model = model.strip()
        tags = self._request("/api/tags")
        models = tags.get("models")
        if not isinstance(models, list) or "error" in tags:
            raise PromptingError(502, "Ollama returned an invalid model list.")
        names = []
        for item in models:
            if not isinstance(item, dict):
                raise PromptingError(502, "Ollama returned an invalid model list.")
            name = item.get("name", item.get("model"))
            if (not isinstance(name, str) or not name.strip()
                    or "\x00" in name or len(name) > MAX_MODEL_CHARS):
                raise PromptingError(502, "Ollama returned an invalid model list.")
            try:
                name.encode("utf-8")
            except UnicodeEncodeError:
                raise PromptingError(502, "Ollama returned an invalid model list.") from None
            names.append(name)

        selected = next((name for name in names if name == model), None)
        if selected is None:
            selected = next((name for name in names
                             if name.removesuffix(":latest") == model.removesuffix(":latest")), None)
        if selected is None and ":" not in model.rsplit("/", 1)[-1]:
            selected = next((name for name in names if name.startswith(model + ":")), None)
        if selected is None:
            raise PromptingError(503, "The selected model is unavailable in Ollama.")

        result = self._request("/api/generate", {
            "model": selected,
            "prompt": prompt,
            "stream": False,
        })
        output = result.get("response")
        if ("error" in result or result.get("done", True) is not True
                or not isinstance(output, str) or not output.strip() or "\x00" in output):
            raise PromptingError(502, "Ollama could not generate a complete response.")
        try:
            output.encode("utf-8")
        except UnicodeEncodeError:
            raise PromptingError(502, "Ollama returned an invalid response.") from None
        return output
