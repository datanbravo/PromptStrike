"""Small, fail-closed operator gate for prototype write/scan endpoints.

This is NOT a full production auth implementation; integrate with the project's
actual authentication and authorization service before deploying beyond demos.
"""

import os
from secrets import compare_digest
from typing import Annotated
from fastapi import Header, HTTPException


def require_operator_token(
    x_promptstrike_operator_token: Annotated[str | None, Header()] = None,
) -> None:
    expected = os.getenv("PROMPTSTRIKE_OPERATOR_TOKEN", "")
    if not expected:
        raise HTTPException(503, "Operator authorization has not been configured")
    if not isinstance(x_promptstrike_operator_token, str) or not compare_digest(
        x_promptstrike_operator_token.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(403, "Operator authorization required")


require_pyrit_operator = require_operator_token
