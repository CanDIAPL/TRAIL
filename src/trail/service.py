"""Owner-scoped service API with optional deployment-configured browser gateways."""

from __future__ import annotations

import contextlib
import html
import importlib.util
import json
import logging
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .autofill import AutofillService
from .autofill_diagnostics import safe_diagnostic, safe_error_code
from .autofill_provider import configured_provider
from .autofill_sources import AutofillError, github_source_access
from .compiler import compile_graph, compile_task
from .execution import get_executor
from .jobs import IdempotencyConflict, JobStore
from .handoffs import HandoffError, HandoffStore
from .metadata import ValidationError
from .orchestrator import JobManager
from .pipeline_library import PipelineLibrary, PipelineLibraryError, trusted_profile, verify_library_origin
from .registry import catalog, integration_health, preset_catalog, public_catalog
from .security import authenticated_owner
from .type_catalog import public_types
from .validation import validate_pipeline
from .workflows import enrich_registered_output_schemas


def ui_path(setting: str) -> str:
    """Only deployment-selected, same-origin routes may receive browser requests."""
    value = os.environ.get(setting, "")
    if value and (len(value) > 256 or not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", value)):
        raise RuntimeError(f"{setting} must be empty or a fixed same-origin URL path")
    return value


def _held_qa_owner(authority, root, start_workers):
    if authority is None:
        return None
    # This opt-in instance only reports an owner-bound hold. Never connect
    # ordinary worker startup or an implicit TRAIL_STATE_DIR to it.
    if (start_workers or not isinstance(root, Path) or not root.is_absolute()
            or not root.is_dir() or root.resolve() != root):
        raise RuntimeError("Held source review requires an explicit private state root and no workers")
    # Optional dependency, installed and checked only by the trusted operator
    # factory. The ordinary TRAIL CLI never imports or configures it.
    try:
        from silken.trail.source_authority_closure import Policy, ReservedStageScope, StageClosure
    except ImportError:
        raise RuntimeError("Held source review requires the separately installed exact authority") from None
    if type(authority) not in (ReservedStageScope, StageClosure) or type(authority.policy) is not Policy:
        raise RuntimeError("Held source review requires the selected staged source authority")
    native_root = authority.policy.state_root
    if root.is_relative_to(native_root) or native_root.is_relative_to(root):
        raise RuntimeError("Held source review requires state distinct from native source custody")
    scope = authority.policy.scope
    if scope.deployment != "staging" or not scope.namespace.startswith("qa-") or not re.fullmatch(r"[a-f0-9]{64}", scope.owner_key):
        raise RuntimeError("Held source review requires the exact reserved staging owner")
    return scope.owner_key


def create_app(*, root: Path | None = None, token: str | None = None, start_workers: bool = True,
               autofill=None, source_stage_authority=None) -> FastAPI:
    held_owner = _held_qa_owner(source_stage_authority, root, start_workers)
    state_root = root or Path(os.environ.get("TRAIL_STATE_DIR", "/var/lib/trail"))
    api_token = token if token is not None else os.environ.get("TRAIL_API_TOKEN", "")
    store = JobStore(state_root)
    handoffs = HandoffStore(store)
    pipelines = PipelineLibrary(state_root)
    manager = JobManager(store, int(os.environ.get("TRAIL_CONCURRENCY", "2")))
    autofill = autofill or AutofillService(state_root, configured_provider())
    jobs_path = ui_path("TRAIL_UI_JOBS_PATH")
    api_path = ui_path("TRAIL_UI_API_PATH") or (jobs_path.removesuffix("/jobs") if jobs_path.endswith("/jobs") else "")
    tools_path = ui_path("TRAIL_UI_TOOLS_PATH")
    session_path = ui_path("TRAIL_UI_SESSION_PATH")
    login_path = ui_path("TRAIL_UI_LOGIN_PATH")
    if login_path and not session_path:
        raise RuntimeError("TRAIL_UI_LOGIN_PATH requires TRAIL_UI_SESSION_PATH")
    output_path = ui_path("TRAIL_UI_OUTPUT_PATH")

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if len(api_token) < 32:
            raise RuntimeError("TRAIL_API_TOKEN must contain at least 32 random characters")
        if held_owner is None:
            get_executor(os.environ.get("TRAIL_EXECUTOR", "pipetask"))
            catalog()
            preset_catalog()
        if start_workers:
            manager.start()
        yield
        if start_workers:
            manager.stop()
        await autofill.close()

    app = FastAPI(title="TRAIL", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.store = store
    app.state.handoffs = handoffs
    app.state.pipelines = pipelines
    app.state.autofill = autofill
    static_root = Path(__file__).parent / "static"
    base_path = os.environ.get("TRAIL_BASE_PATH", "/launch/trail").rstrip("/")
    if not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", base_path):
        raise RuntimeError("TRAIL_BASE_PATH must be a fixed URL path")
    launch_paths = tuple(dict.fromkeys(("/launch/trail", base_path)))
    app.mount("/assets", StaticFiles(directory=static_root), name="assets")
    for index, prefix in enumerate(launch_paths):
        app.mount(prefix + "/assets", StaticFiles(directory=static_root), name=f"prefixed-assets-{index}")

    @app.middleware("http")
    async def headers_and_limits(request: Request, call_next):
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            return JSONResponse({"error": "Invalid Content-Length"}, status_code=400)
        if length > 1_048_576 or length < 0:
            return JSONResponse({"error": "Request body is too large"}, status_code=413)
        response = await call_next(request)
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'self'"})
        return response

    def identity(request: Request, *, held_submit: bool = False):
        try:
            if held_owner is not None and any(len(request.headers.getlist(name)) != 1
                    for name in ("authorization", "x-candiapl-issuer", "x-candiapl-subject")):
                raise PermissionError()
            issuer, subject = request.headers.get("x-candiapl-issuer"), request.headers.get("x-candiapl-subject")
            key = authenticated_owner(request.headers.get("authorization"), issuer, subject, api_token)
            if held_owner is not None and (key != held_owner or request.query_params and held_submit
                    or request.method not in {"GET", "HEAD"} and not held_submit):
                raise HTTPException(404, "Run access status not available")
            return key, {"issuer": issuer, "subject": subject}
        except PermissionError:
            raise HTTPException(401, "Authentication required")
        except ValidationError as exc:
            raise HTTPException(400, str(exc))

    async def body(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 1_048_576:
                raise HTTPException(413, "Request body is too large")
        try:
            return json.loads(data)
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Expected a JSON request body")

    @app.exception_handler(ValidationError)
    async def validation_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(IdempotencyConflict)
    async def conflict(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(AutofillError)
    async def autofill_error(request, exc):
        # Retain only finite diagnostics, never raw provider output, source,
        # credentials, request bodies, or exception/traceback text.
        reference = uuid.uuid4().hex
        diagnostic = safe_diagnostic(getattr(exc, "diagnostic", None))
        logging.getLogger("trail.autofill").warning("Auto-fill failed %s", json.dumps({
            "requestId": reference, "code": safe_error_code(exc.code),
            "diagnostic": diagnostic,
        }, sort_keys=True))
        return JSONResponse({"error": exc.message, "code": exc.code,
                             "requestId": reference, "diagnostic": diagnostic}, status_code=exc.status)

    @app.exception_handler(PipelineLibraryError)
    async def pipeline_library_error(request, exc):
        return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)

    @app.exception_handler(HandoffError)
    async def handoff_error(request, exc):
        return JSONResponse({"error": exc.message}, status_code=exc.status)

    @app.get("/healthz")
    async def health():
        try:
            installed = importlib.util.find_spec("lsst.ctrl.mpexec") is not None
        except ModuleNotFoundError:
            installed = False
        return {"status": "ok", "version": __version__, "build_commit": os.environ.get("TRAIL_BUILD_COMMIT", "unknown"), "executor": os.environ.get("TRAIL_EXECUTOR", "pipetask"), "pipetaskAvailable": installed, **integration_health()}

    @app.get("/api/build-info")
    async def build_info():
        return {"name": "TRAIL", "fullName": "Task Routing, Automation, and Integration Layer", "version": __version__, "commit": os.environ.get("TRAIL_BUILD_COMMIT", "unknown"), "executor": os.environ.get("TRAIL_EXECUTOR", "pipetask"), "compilerSchemaVersion": 1}

    @app.get("/", response_class=HTMLResponse)
    async def landing(request: Request):
        forwarded = request.headers.get("x-forwarded-prefix")
        direct = request.url.path.rstrip("/")
        prefix = forwarded if forwarded in launch_paths else direct if direct in launch_paths else base_path
        links = []
        if login_path:
            # Referral is deliberately disabled. Return only to this verified
            # mount, never a user-supplied URL, private selection, or query.
            target = html.escape(login_path + "?" + urlencode({"returnTo": prefix + "/"}), quote=True)
            links.append(f'<a id="gateway-sign-in" class="secondary gateway-sign-in" href="{target}" hidden><span data-icon="lock"></span>Sign in</a>')
        if tools_path:
            links.append(f'<a class="secondary" href="{html.escape(tools_path, quote=True)}">All tools</a>')
        return (static_root / "index.html").read_text(encoding="utf-8").replace("__VERSION__", html.escape(__version__, quote=True)).replace("__BASE__", prefix).replace("__NAVIGATION__", "".join(links)).replace("__JOBS_PATH__", html.escape(jobs_path, quote=True)).replace("__API_PATH__", html.escape(api_path, quote=True)).replace("__SESSION_PATH__", html.escape(session_path, quote=True)).replace("__OUTPUT_PATH__", html.escape(output_path, quote=True))

    for prefix in launch_paths:
        app.add_api_route(prefix, landing, response_class=HTMLResponse, methods=["GET"])
        app.add_api_route(prefix + "/", landing, response_class=HTMLResponse, methods=["GET"])

    @app.get("/api/adapters")
    async def adapters(request: Request):
        identity(request)
        return {"schemaVersion": 1, "adapters": public_catalog()}

    @app.get("/api/types")
    async def types(request: Request):
        identity(request)
        return public_types()

    @app.post("/api/validate-pipeline")
    async def validate_pipeline_(request: Request):
        identity(request)
        return validate_pipeline(await body(request), catalog(refresh_published=True))

    @app.get("/api/autofill/status")
    async def autofill_status(request: Request):
        identity(request)
        return await autofill.availability()

    @app.post("/api/autofill")
    async def autofill_(request: Request):
        owner, _ = identity(request)
        # GitHub access arrives only from the trusted MMP service after its user
        # connection/registration checks. It is never an end-user JSON parameter.
        source_access = github_source_access(request.headers.get("x-candiapl-github-token"), request.headers.get("x-candiapl-github-repository-id"))
        return await autofill.analyze(owner, await body(request), request.headers.get("x-candiapl-repository"), source_access=source_access)

    @app.post("/api/compile")
    async def compile_(request: Request):
        identity(request)
        return compile_task(await body(request), set(catalog(refresh_published=True)))

    @app.post("/api/compile-pipeline")
    async def compile_pipeline_(request: Request):
        identity(request)
        payload, entries = await body(request), catalog(refresh_published=True)
        if isinstance(payload, dict) and "pipeline" in payload:
            payload = {**payload, "pipeline": enrich_registered_output_schemas(payload["pipeline"], entries)}
        return compile_graph(payload, set(entries))

    def library_call(operation):
        try:
            return operation()
        except ValidationError:
            # Library errors must not disclose arbitrary private field values.
            raise PipelineLibraryError() from None

    @app.get("/api/pipelines")
    async def pipeline_list(request: Request, collection: str | None = None, offset: int = 0, limit: int = 100):
        owner, _ = identity(request)
        return library_call(lambda: pipelines.list(owner, trusted_profile(request.headers), collection, offset=offset, limit=limit))

    @app.post("/api/pipelines", status_code=201)
    async def pipeline_create(request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.create(owner, trusted_profile(request.headers), payload))}

    @app.get("/api/pipelines/public/{pipeline_id}/revisions/{revision}")
    async def pipeline_public(pipeline_id: str, revision: int, request: Request):
        owner, _ = identity(request)
        return {"pipeline": library_call(lambda: pipelines.get_public(owner, pipeline_id, revision))}

    @app.post("/api/pipelines/public/{pipeline_id}/revisions/{revision}/fork", status_code=201)
    async def pipeline_fork(pipeline_id: str, revision: int, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.fork(owner, trusted_profile(request.headers), pipeline_id, revision, payload))}

    @app.get("/api/pipelines/{pipeline_id}/revisions/{revision}")
    async def pipeline_private_revision(pipeline_id: str, revision: int, request: Request):
        owner, _ = identity(request)
        return {"pipeline": library_call(lambda: pipelines.get(owner, pipeline_id, revision))}

    @app.get("/api/pipelines/{pipeline_id}")
    async def pipeline_private(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        return {"pipeline": library_call(lambda: pipelines.get(owner, pipeline_id))}

    @app.put("/api/pipelines/{pipeline_id}")
    async def pipeline_update(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.update(owner, trusted_profile(request.headers), pipeline_id, payload))}

    @app.post("/api/pipelines/{pipeline_id}/export")
    async def pipeline_export(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return library_call(lambda: pipelines.export(owner, pipeline_id, payload))

    @app.post("/api/pipelines/{pipeline_id}/publish", status_code=201)
    async def pipeline_publish(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.publish(owner, trusted_profile(request.headers), pipeline_id, payload))}

    @app.post("/api/pipelines/{pipeline_id}/unpublish")
    async def pipeline_unpublish(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.unpublish(owner, pipeline_id, payload))}

    @app.delete("/api/pipelines/{pipeline_id}")
    async def pipeline_delete(pipeline_id: str, request: Request):
        owner, _ = identity(request)
        payload = await body(request)
        return {"pipeline": library_call(lambda: pipelines.delete(owner, pipeline_id, payload))}

    if held_owner is not None:
        @app.get("/api/run-access")
        async def staged_run_access(request: Request):
            identity(request)
            if request.query_params:
                raise HTTPException(404, "Run access status not available")
            return {"schemaVersion": 1, "access": "held", "reason": "stage_source_review"}

    @app.get("/api/jobs")
    async def jobs(request: Request, limit: int = 50):
        owner, _ = identity(request)
        return {"jobs": store.list(owner, limit)}

    @app.post("/api/jobs", status_code=202)
    async def submit(request: Request):
        owner, who = identity(request, held_submit=True)
        # A readiness report cannot release paths, parse an attempted job,
        # reserve an ID/idempotency row, or enqueue a provider effect.
        if held_owner is not None:
            return JSONResponse({"error": "staging_run_held"}, status_code=409)
        payload = await body(request)
        if isinstance(payload, dict) and "pipelineLibrary" in payload:
            verify_library_origin(pipelines, owner, payload, catalog(refresh_published=True))
        return store.create(owner, who, payload, request.headers.get("idempotency-key"))

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request, offset: int = 0, limit: int = 100):
        owner, _ = identity(request)
        if offset < 0 or not 1 <= limit <= 200:
            raise HTTPException(400, "Pagination requires offset >= 0 and limit between 1 and 200")
        value = store.get(owner, job_id, offset=offset, limit=limit)
        if value is None:
            raise HTTPException(404, "Job not found")
        return value

    @app.get("/api/jobs/{job_id}/events")
    async def events(job_id: str, request: Request, offset: int = 0, limit: int = 100):
        value = await get_job(job_id, request, offset, limit)
        return {**value, "jobId": job_id}

    @app.post("/api/jobs/{job_id}/handoffs", status_code=201)
    async def create_handoff(job_id: str, request: Request):
        owner, _ = identity(request)
        return handoffs.create(owner, job_id, await body(request))

    @app.get("/api/handoffs/silken/{handoff_id}")
    async def resolve_handoff(handoff_id: str, request: Request):
        owner, _ = identity(request)
        return handoffs.resolve(owner, handoff_id)

    @app.delete("/api/jobs/{job_id}", status_code=202)
    async def cancel(job_id: str, request: Request):
        owner, _ = identity(request)
        value = store.cancel(owner, job_id)
        if value is None:
            raise HTTPException(404, "Job not found")
        return value

    return app
