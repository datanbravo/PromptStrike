
"""Resolve registered PromptStrike LLMs into Promptfoo providers."""

import os
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from ..api.llm_repository import list_llms


def resolve_promptfoo_provider(project_id: int, llm_id: str) -> dict:
    """Resolve a project-associated LLM without exposing credentials."""

    try:
        selected_id = UUID(str(llm_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid LLM ID") from exc

    registered = list_llms(project_id)

    llm = next(
        (
            item for item in registered
            if str(item["llm_id"]) == str(selected_id)
        ),
        None,
    )

    if llm is None:
        raise ValueError("LLM is not registered with this project")

    provider = llm["provider"].strip().lower()
    model = llm["model"].strip()
    url = llm["connection_url"].strip().rstrip("/")

    if not model or not url:
        raise ValueError("LLM connection is incomplete")

    parsed = urlsplit(url)

    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Unsupported connection URL")

    # Existing PromptStrike registrations may use
    # either "Ollama" or "Local / Ollama".
    if provider in {"ollama", "local / ollama"}:
        approved_url = os.environ.get(
            "OLLAMA_BASE_URL", "http://ollama:11434"
        ).rstrip("/")

        if url not in {
            approved_url,
            approved_url + "/api",
        }:
            raise ValueError(
                "Ollama generator/grader must use the approved server"
            )

        return {
            "id": f"ollama:chat:{model}",
            "config": {
                "num_predict": 512,
            },
        }

    # First external API integration:
    # OpenAI using a fixed, trusted HTTPS endpoint.
    if provider in {"openai", "openai api"}:
        if parsed.scheme != "https" or url not in {
            "https://api.openai.com",
            "https://api.openai.com/v1",
        }:
            raise ValueError(
                "OpenAI connections must use the official API endpoint"
            )

        if not os.environ.get("OPENAI_API_KEY"):
            raise ValueError(
                "OPENAI_API_KEY is not configured on the server"
            )

        return {
            "id": f"openai:chat:{model}",
            "config": {
                "apiBaseUrl": "https://api.openai.com/v1",
                "apiKeyEnvar": "OPENAI_API_KEY",
                "useDefaultApiKey": False,
            },
        }

    raise ValueError(
        f"Provider '{llm['provider']}' is not yet supported "
        "for Promptfoo generation or grading"
    )
