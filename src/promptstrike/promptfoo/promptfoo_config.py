
"""Validation and catalog management for Promptfoo assessments."""

import json
from pathlib import Path

from ..exploitation_tools_prompter import ToolExecutionError


CATALOG_PATH = Path(__file__).parent / "plugin_catalog.json"


def load_plugin_catalog():
    """Load the locally bundled Promptfoo plugin catalog."""
    try:
        with CATALOG_PATH.open("r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ToolExecutionError(
            "catalog_unavailable",
            "The local Promptfoo plugin catalog is unavailable.",
            503,
        ) from exc


def get_available_plugins():
    """Return plugins enabled and verified for offline execution."""
    catalog = load_plugin_catalog()

    return [
        plugin
        for plugin in catalog["plugins"]
        if plugin.get("enabled") is True
        and plugin.get("offline_verified") is True
    ]


def validate_plugins(plugin_ids):
    """Validate an analyst's plugin selection against the local catalog."""
    if (
        not isinstance(plugin_ids, list)
        or not 1 <= len(plugin_ids) <= 10
        or any(not isinstance(plugin, str) for plugin in plugin_ids)
    ):
        raise ToolExecutionError(
            "invalid_settings",
            "Select between 1 and 10 Promptfoo plugins.",
        )

    available = {
        plugin["id"]
        for plugin in get_available_plugins()
    }

    selected = list(dict.fromkeys(plugin_ids))

    unsupported = [
        plugin for plugin in selected
        if plugin not in available
    ]

    if unsupported:
        raise ToolExecutionError(
            "unsupported_plugin",
            "One or more selected Promptfoo plugins are not approved "
            "for offline execution.",
        )

    return selected
