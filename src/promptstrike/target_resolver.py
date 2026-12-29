"""Resolve project membership and approved outbound endpoints on the server."""
import json
import os
from urllib.parse import urlsplit
from uuid import UUID

from .exploitation_tools_prompter import AuthorizedTarget, ToolExecutionError


def endpoint_key(value):
    try:
        if not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError()
        parsed = urlsplit(value)
        path = parsed.path.rstrip("/")
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or (path and not (
                    path == "/v1"
                    or path.endswith("/v1")
                    or path.endswith("/chat/completions")
                ))):
            raise ValueError()
        return (parsed.scheme, parsed.hostname.lower(),
                parsed.port or (443 if parsed.scheme == "https" else 80), path)
    except (ValueError, TypeError, AttributeError):
        raise ToolExecutionError("invalid_endpoint", "The registered target endpoint is invalid.") from None


class TargetResolver:
    def __init__(self, projects, approved_endpoints=None):
        self.projects = projects
        self.approved_endpoints = approved_endpoints

    def _approved(self):
        endpoints = self.approved_endpoints
        if endpoints is None:
            raw = os.environ.get("PROMPTSTRIKE_APPROVED_ENDPOINTS")
            if raw is None:
                raw = os.environ.get("GARAK_APPROVED_ENDPOINTS", "[]")
            try:
                endpoints = json.loads(raw)
            except (TypeError, ValueError):
                raise ToolExecutionError("invalid_configuration", "The server endpoint allowlist is invalid.", 503) from None
        if not isinstance(endpoints, (list, tuple)) or any(not isinstance(url, str) for url in endpoints):
            raise ToolExecutionError("invalid_configuration", "The server endpoint allowlist is invalid.", 503)
        try:
            return {endpoint_key(url) for url in endpoints}
        except ToolExecutionError:
            raise ToolExecutionError("invalid_configuration", "The server endpoint allowlist is invalid.", 503) from None

    def resolve(
        self,
        project_id: int,
        llm_id,
        *,
        attack_id=None,
        enforce_endpoint_allowlist=True,
        require_connected=False,
    ) -> AuthorizedTarget:
        if type(project_id) is not int or not 0 < project_id <= 9223372036854775807:
            raise ToolExecutionError("invalid_project", "A positive project ID is required.")
        try:
            identity = UUID(str(llm_id))
            attack_identity = UUID(str(attack_id)) if attack_id is not None else None
        except (TypeError, ValueError):
            raise ToolExecutionError("invalid_target", "A valid target identity is required.") from None
        project = self.projects.get_project(project_id)
        if project is None:
            raise ToolExecutionError("project_not_found", "Project not found.", 404)
        row = next((item for item in project.get("llms", []) if str(item.get("llm_id")) == str(identity)), None)
        if row is None:
            raise ToolExecutionError("target_not_found", "Target not found in this project.", 404)
        provider, model, url = row.get("provider"), row.get("model"), row.get("connection_url")
        if not all(isinstance(value, str) and value.strip() for value in (provider, model, url)):
            raise ToolExecutionError("invalid_target", "The registered target is incomplete.", 409)
        connection_status = row.get("connection_status")
        if require_connected and connection_status != "connected":
            raise ToolExecutionError(
                "connection_not_tested",
                "Test the registered LLM connection before launching this tool.",
                409,
            )
        if enforce_endpoint_allowlist and endpoint_key(url) not in self._approved():
            raise ToolExecutionError("endpoint_not_approved", "The target endpoint is not approved by the server operator.", 403)
        return AuthorizedTarget(
            project_id, identity, provider.strip().lower(), model.strip(),
            url.rstrip("/"), attack_identity,
            connection_status=connection_status,
        )
