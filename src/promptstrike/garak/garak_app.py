"""Add Garak routes to the shared application without changing its source layout.

Bind to loopback until the shared caller authorization contract is implemented.
"""
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError

from promptstrike.app import app

from .garak_routes import router

app.include_router(router)

shared_validation_handler = app.exception_handlers[RequestValidationError]


@app.exception_handler(RequestValidationError)
async def garak_validation_error(request, error):
    # Shared project bodies use 400; the Garak contract keeps validation at 422.
    route = request.scope.get('route')
    if getattr(route, 'path', '').startswith('/api/projects/{project_id}/garak/'):
        return await request_validation_exception_handler(request, error)
    return await shared_validation_handler(request, error)
