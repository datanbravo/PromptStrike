"""Shared request options for local Ollama inference."""


def ollama_inference_options() -> dict[str, int]:
    """Return fresh options with a fixed CPU thread budget for VM inference."""
    return {"num_thread": 1}
