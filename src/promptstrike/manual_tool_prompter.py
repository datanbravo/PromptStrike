"""Project-targeted manual execution using the existing Ollama client."""
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.parse import urlsplit

from .exploitation_tools_prompter import ExploitationToolsPrompter, ToolExecutionError, ToolExecutionResult
from .manual_prompting import ManualPrompter, PromptingError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class ManualToolPrompter(ExploitationToolsPrompter):
    tool_name = "manual"
    supported_flags = frozenset({"max_tokens"})

    def __init__(self, client_factory=ManualPrompter):
        super().__init__()
        self.client_factory = client_factory

    def _validate_flags(self, flags):
        tokens = flags.get("max_tokens")
        if tokens is not None and (type(tokens) is not int or not 1 <= tokens <= 32768):
            raise ToolExecutionError("invalid_settings", "Max tokens must be between 1 and 32768.")

    def _client(self, target, flags, timeout=60, api_key=""):
        options = {"num_predict": flags["max_tokens"]} if "max_tokens" in flags else {}
        headers = {"Authorization": "Bearer " + api_key} if api_key else {}
        return self.client_factory(base_url=target.connection_url, timeout=timeout,
                                   request_opener=build_opener(NoRedirect()).open,
                                   options=options, request_headers=headers)

    def _connect(self, target, flags):
        self._check_connection(target, flags)

    def _connect_with_api_key(self, target, flags, api_key):
        self._check_connection(target, flags, api_key)

    def _check_connection(self, target, flags, api_key=""):
        if target.provider not in {"ollama", "local / ollama"}:
            raise ToolExecutionError("unsupported_provider", "Manual execution currently supports approved Ollama targets only.", 409)
        if urlsplit(target.connection_url).path not in {"", "/"}:
            raise ToolExecutionError("unsupported_endpoint", "Manual Ollama execution requires an approved root endpoint.", 409)
        try:
            result = self._client(target, flags, timeout=5, api_key=api_key)._request("/api/tags")
            if not isinstance(result.get("models"), list):
                raise ToolExecutionError("invalid_output", "Ollama returned an invalid model list.", 502)
        except PromptingError as error:
            raise ToolExecutionError("connection_failed", error.message, error.status_code) from None

    def _execute(self, target, prompt, flags):
        return self._send(target, prompt, flags)

    def _execute_with_api_key(self, target, prompt, flags, api_key):
        return self._send(target, prompt, flags, api_key)

    def _send(self, target, prompt, flags, api_key=""):
        if prompt is None:
            raise ToolExecutionError("invalid_prompt", "A nonempty prompt is required.")
        try:
            output = self._client(target, flags, api_key=api_key).send(target.model, prompt)
        except PromptingError as error:
            code = "model_unavailable" if error.status_code == 503 and "model" in error.message else "generation_failed"
            raise ToolExecutionError(code, error.message, error.status_code) from None
        return ToolExecutionResult("completed", prompt, output,
                                   tool_result={"tool": "manual", "model": target.model})
