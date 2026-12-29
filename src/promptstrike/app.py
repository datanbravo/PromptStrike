
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import psycopg

from .api.template_routes import router as prompt_template_router
from .api.attack_routes import router as attack_router
from .api.db import get_connection
from .api.llm_routes import router as llm_router
from .api.project_routes import router as project_router
from .api.endpoint_routes import router as endpoint_router
from .main import router as manual_router
from .api.assessment_routes import router as assessment_router
from .api.results_routes import router as results_router
from .api.pyrit_routes import router as pyrit_router
from .api.pyrit_web_routes import router as pyrit_web_router
from .api.report_routes import router as report_router
from .api.promptfoo_catalog_routes import router as promptfoo_catalog_router
from .promptfoo.promptfoo_routes import router as promptfoo_run_router

app = FastAPI(title="PromptStrike API")

app.include_router(prompt_template_router)
app.include_router(project_router)
app.include_router(endpoint_router)
app.include_router(llm_router)
app.include_router(attack_router)
app.include_router(manual_router, prefix="/api")
app.include_router(assessment_router)
app.include_router(results_router)
app.include_router(pyrit_router)
app.include_router(pyrit_web_router)
app.include_router(report_router)
app.include_router(promptfoo_catalog_router)
app.include_router(promptfoo_run_router)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SVELTE_BUILD = PROJECT_ROOT / "frontend-sveltekit" / "build"

if (SVELTE_BUILD / "_app").is_dir():
    app.mount(
        "/svelte/_app",
        StaticFiles(directory=SVELTE_BUILD / "_app"),
        name="svelte-assets"
    )


@app.get("/svelte", include_in_schema=False)
@app.get("/svelte/", include_in_schema=False)
@app.get("/svelte/{path:path}", include_in_schema=False)
def svelte_frontend(path: str = ""):
    if not (SVELTE_BUILD / "index.html").is_file():
        return JSONResponse(
            {"detail": "Build frontend-sveltekit with npm run build before opening the UI."},
            status_code=503,
        )
    return FileResponse(SVELTE_BUILD / "index.html")


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/svelte/")


@app.get("/api/health")
def health_check():
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")

        return {
            "status": "ok",
            "database": "connected"
        }

    except (psycopg.Error, RuntimeError):
        return JSONResponse({
            "status": "error",
            "database": "disconnected"
        }, status_code=503)


@app.exception_handler(psycopg.Error)
def database_error(request, error):
    return JSONResponse({"detail": "Database operation could not be completed."}, status_code=503)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path.startswith("/api/projects/") and "/garak/" in request.url.path:
        return await request_validation_exception_handler(request, error)
    if '/llms' in request.url.path:
        return JSONResponse({'detail': 'Invalid LLM request. Check the required fields and their lengths.'}, status_code=400)
    if request.url.path.startswith("/api/projects") and any(
        item["loc"][0] == "body" for item in error.errors()
    ):
        return JSONResponse({"detail": jsonable_encoder(error.errors())}, status_code=400)
    return await request_validation_exception_handler(request, error)
