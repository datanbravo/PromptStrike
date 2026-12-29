
"""Plugin catalog from the installed Promptfoo CLI."""

import re
import subprocess
from functools import lru_cache

from fastapi import APIRouter, HTTPException

router = APIRouter(
    prefix="/api/promptfoo",
    tags=["Promptfoo"],
)

PLUGIN_LINE = re.compile(
    r"^([a-z0-9][a-z0-9:_-]*):\s+(.+)$"
)


@lru_cache(maxsize=1)
def load_plugins():
    try:
        result = subprocess.run(
            ["promptfoo", "redteam", "plugins"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    except (
        FileNotFoundError,
        subprocess.TimeoutExpired,
        subprocess.CalledProcessError,
    ) as exc:
        raise RuntimeError(
            "Promptfoo plugin catalog unavailable"
        ) from exc

    plugins = []

    for line in result.stdout.splitlines():
        match = PLUGIN_LINE.match(line.strip())

        if not match:
            continue

        plugin_id, description = match.groups()

        plugins.append({
            "id": plugin_id,
            "name": plugin_id.replace("-", " ").replace(":", " / ").title(),
            "description": description,
            "category": (
                plugin_id.split(":")[0]
                if ":" in plugin_id
                else "general"
            ),
            "offline_verified": plugin_id in {
                "policy",
                "hallucination",
            },
        })

    if not plugins:
        raise RuntimeError("No plugins found")

    return sorted(plugins, key=lambda p: p["id"])


@router.get("/plugins")
def get_promptfoo_plugins():
    try:
        plugins = load_plugins()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    return {
        "count": len(plugins),
        "plugins": plugins,
    }
