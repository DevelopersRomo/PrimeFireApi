# Skip DB creation during pytest — conftest manages its own SQLite engine.
# This guard prevents connection errors when no SQL Server is available.
import logging
import os as _os
import pathlib
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from api.agreements import router as agreements_router
from api.auth import router as auth_router
from api.backups import router as backups_router
from api.catalogs import router as catalogs_router
from api.countries import router as countries_router
from api.curriculums import router as curriculums_router
from api.customer_attachments import router as customer_attachments_router
from api.customer_contacts import router as customer_contacts_router
from api.customer_notes import router as customer_notes_router
from api.customers import router as customers_router

# Config
from api.dependencies import require_authentication
from api.employees import router as employees_router
from api.expense_messages import router as expense_messages_router
from api.expense_receipts import router as expense_receipts_router
from api.expenses import router as expenses_router
from api.hardware_inventory import router as hardware_inventory_router
from api.home_posts import router as home_posts_router
from api.impersonation import router as impersonation_router
from api.inventory import router as inventory_router

# Routers
from api.it.router import router as it_router
from api.jobs import router as jobs_router
from api.licenses import router as licenses_router
from api.modules import router as modules_router
from api.notifications import router as notifications_router
from api.onboarding import router as onboarding_router
from api.onboarding_catalog import router as onboarding_catalog_router
from api.onboarding_documents import router as onboarding_documents_router
from api.onboarding_requirements import router as onboarding_requirements_router
from api.permissions import router as permissions_router
from api.product_attachments import router as product_attachments_router
from api.product_bulk_imports import router as product_bulk_imports_router
from api.products import router as products_router
from api.quotation_items import router as quotation_items_router
from api.quotations import router as quotations_router
from api.roles import router as roles_router
from api.tenants import router as tenants_router
from api.ticket_attachments import router as ticket_attachments_router
from api.ticket_messages import router as ticket_messages_router
from api.tickets import router as tickets_router
from api.time_off import router as time_off_router
from api.timesheet import router as timesheet_router

# DB
from bd.connection import create_db_and_tables
from core.body_limit import BodyLimitMiddleware
from core.config import AZURE_AUTH_SCHEME, settings
from models.employees import Employees

if not _os.environ.get("PYTEST_RUNNING"):
    create_db_and_tables()


_scheduler_lock_handle = None


def _acquire_scheduler_lock() -> bool:
    """Acquire the process-wide scheduler lock.

    With multiple workers, each process executes lifespan events. Employee sync
    and ticket recurrence schedulers must run in a single worker to avoid
    duplicate jobs.
    """
    global _scheduler_lock_handle  # noqa: PLW0603
    import tempfile

    lock_path = pathlib.Path(tempfile.gettempdir()) / "primefire_api_schedulers.lock"
    try:  # noqa: PLW0717
        handle = lock_path.open("a+", encoding="utf-8")
        try:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        _scheduler_lock_handle = handle  # Keep the lock alive for the process lifetime.
        return True
    except OSError:
        return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio

    with suppress(Exception):
        await AZURE_AUTH_SCHEME.openid_config.load_config()

    is_scheduler_worker = _acquire_scheduler_lock()

    sync_task = None

    if settings.SYNC_EMPLOYEES_PRIMEFIRE and is_scheduler_worker and not _os.environ.get("PYTEST_RUNNING"):
        try:  # noqa: PLW0717
            from core.background_tasks import sync_scheduler

            async def run_startup_sync() -> None:
                try:
                    if settings.ENABLE_AUTO_SYNC:
                        await sync_scheduler.start_periodic_sync(interval_hours=settings.SYNC_INTERVAL_HOURS)
                    else:
                        await sync_scheduler.sync_on_startup()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

            sync_task = asyncio.create_task(run_startup_sync())

        except Exception:
            pass

    # Start ticket recurrence scheduler (solo en el scheduler worker)
    recurrence_task = None
    if is_scheduler_worker:
        try:
            from core.ticket_recurrence_scheduler import recurrence_scheduler

            recurrence_task = asyncio.create_task(
                recurrence_scheduler.start(interval_seconds=settings.RECURRENCE_JOB_INTERVAL_HOURS * 3600)
            )
        except Exception:
            pass

    # SLA-at-risk warnings via Novu (solo en el scheduler worker; no-op sin NOVU_SECRET_KEY)
    sla_warning_task = None
    if is_scheduler_worker:
        from core.ticket_sla_scheduler import run_sla_warning_loop

        sla_warning_task = asyncio.create_task(run_sla_warning_loop())

    # Daily expired license digest (email + Novu), solo en el scheduler worker
    license_digest_task = None
    if is_scheduler_worker:
        from core.license_expiry_scheduler import run_license_expiry_digest_loop

        license_digest_task = asyncio.create_task(run_license_expiry_digest_loop())

    # Onboarding credentials expiring in 30 / 7 days (email), solo en el scheduler worker
    onboarding_expiry_task = None
    if is_scheduler_worker and not _os.environ.get("PYTEST_RUNNING"):
        from core.onboarding_expiry_scheduler import run_onboarding_expiry_alert_loop

        onboarding_expiry_task = asyncio.create_task(run_onboarding_expiry_alert_loop())

    post_mentions_task = None
    if is_scheduler_worker and not _os.environ.get("PYTEST_RUNNING"):
        from core.home_post_mentions_scheduler import run_post_mentions_loop

        post_mentions_task = asyncio.create_task(run_post_mentions_loop())

    # Official US/MX/DO/PR holidays for this year and next (insert-only), solo en el scheduler worker
    holidays_task = None
    # Never under pytest: the lifespan there still points at the real database from .env.
    if is_scheduler_worker and settings.OFFICIAL_HOLIDAYS_AUTOLOAD and not _os.environ.get("PYTEST_RUNNING"):
        from core.official_holidays_scheduler import run_official_holidays_loop

        holidays_task = asyncio.create_task(run_official_holidays_loop())

    try:
        yield
    finally:
        if sync_task and not sync_task.done():
            sync_task.cancel()

        try:
            from core.background_tasks import sync_scheduler

            await sync_scheduler.stop_periodic_sync()
        except Exception:
            pass

        if recurrence_task and not recurrence_task.done():
            recurrence_task.cancel()
            with suppress(asyncio.CancelledError):
                await recurrence_task

        if sla_warning_task and not sla_warning_task.done():
            sla_warning_task.cancel()
            with suppress(asyncio.CancelledError):
                await sla_warning_task

        if license_digest_task and not license_digest_task.done():
            license_digest_task.cancel()
            with suppress(asyncio.CancelledError):
                await license_digest_task

        if onboarding_expiry_task and not onboarding_expiry_task.done():
            onboarding_expiry_task.cancel()
            with suppress(asyncio.CancelledError):
                await onboarding_expiry_task

        if post_mentions_task and not post_mentions_task.done():
            post_mentions_task.cancel()
            with suppress(asyncio.CancelledError):
                await post_mentions_task

        if holidays_task and not holidays_task.done():
            holidays_task.cancel()
            with suppress(asyncio.CancelledError):
                await holidays_task

        try:
            from core.ticket_recurrence_scheduler import recurrence_scheduler

            await recurrence_scheduler.stop()
        except Exception:
            pass


app = FastAPI(
    title="PrimeFire API",
    version="1.0.0",
    lifespan=lifespan,
    swagger_ui_oauth2_redirect_url="/docs/oauth2-redirect",
    swagger_ui_init_oauth={
        "usePkceWithAuthorizationCodeGrant": True,
        "clientId": settings.BACKEND_CLIENT_ID,
        "scopes": settings.scope_name,
    },
    swagger_ui_parameters={
        "docExpansion": "none",
        "persistAuthorization": True,
    },
)


@app.exception_handler(SQLAlchemyTimeoutError)
async def handle_database_pool_timeout(request: Request, exc: SQLAlchemyTimeoutError) -> JSONResponse:
    """Return a retryable response when the SQL connection pool is saturated."""
    logging.getLogger(__name__).warning("Database pool timeout on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "Database is temporarily busy. Please try again."},
        headers={"Retry-After": "5"},
    )


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title="PrimeFire API",
        version="1.0.0",
        description="PrimeFire API with Azure AD authentication",
        routes=app.routes,
    )

    components = openapi_schema.setdefault("components", {})
    security_schemes = components.setdefault("securitySchemes", {})

    # Preserve existing schemes and expose both Azure PKCE and local token auth.
    security_schemes.update(
        {
            "AzureAD_PKCE_single_tenant": {
                "type": "oauth2",
                "flows": {
                    "authorizationCode": {
                        "authorizationUrl": f"https://login.microsoftonline.com/{settings.TENANT_ID}/oauth2/v2.0/authorize",
                        "tokenUrl": f"https://login.microsoftonline.com/{settings.TENANT_ID}/oauth2/v2.0/token",
                        "scopes": settings.scopes,
                    }
                },
            },
            "LocalPasswordAuth": {"type": "oauth2", "flows": {"password": {"tokenUrl": "/auth/token", "scopes": {}}}},
            "BearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
            "ContactTokenAuth": {
                "type": "apiKey",
                "in": "header",
                "name": "x-contact-token",
                "description": "Static token for /notifications/send/contact-primefire",
            },
        }
    )

    openapi_schema["security"] = [
        {"AzureAD_PKCE_single_tenant": list(settings.scopes.keys())},
        {"LocalPasswordAuth": []},
        {"BearerAuth": []},
    ]

    contact_path = openapi_schema.get("paths", {}).get(
        "/notifications/send/contact-primefire",
        {},
    )
    contact_post = contact_path.get("post")
    if contact_post:
        contact_post["security"] = [{"ContactTokenAuth": []}]

    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi


origins = [
    "https://primefireapp-cgh0c9ace5haapcc.mexicocentral-01.azurewebsites.net",
    "https://app.devromo.com",
    "https://app.primefire.us",
    "http://localhost:4200",
    "http://localhost:4201",
]

# Added before CORS so a 413 still leaves through the CORS layer and the browser can read it.
app.add_middleware(BodyLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Custom CORS middleware for open endpoints like contact-primefire
class OpenCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        open_paths = {
            "/notifications/send/contact-primefire",
            "/notifications/send/contact-primefire/",
        }

        if request.url.path in open_paths:
            if request.method == "OPTIONS":
                # Handle preflight here so this endpoint is CORS-open regardless of global origins.
                return Response(
                    status_code=204,
                    headers={
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "POST, OPTIONS",
                        "Access-Control-Allow-Headers": request.headers.get(
                            "access-control-request-headers",
                            "*",
                        ),
                        "Access-Control-Max-Age": "86400",
                    },
                )

            response = await call_next(request)
            response.headers["Access-Control-Allow-Origin"] = "*"
            response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = request.headers.get(
                "access-control-request-headers",
                "*",
            )
            return response
        return await call_next(request)


app.add_middleware(OpenCORSMiddleware)

# Routers
app.include_router(licenses_router, prefix="/licenses", tags=["licenses"])
app.include_router(employees_router, prefix="/employees", tags=["employees"])
app.include_router(onboarding_router, prefix="/onboarding", tags=["onboarding"])
app.include_router(onboarding_catalog_router, prefix="/onboarding", tags=["onboarding"])
app.include_router(onboarding_requirements_router, prefix="/onboarding", tags=["onboarding"])
app.include_router(onboarding_documents_router, prefix="/onboarding", tags=["onboarding"])
app.include_router(jobs_router, prefix="/jobs", tags=["jobs"])
app.include_router(curriculums_router, prefix="/curriculums", tags=["curriculums"])
app.include_router(roles_router, prefix="/roles", tags=["roles"])
app.include_router(countries_router, prefix="/countries", tags=["countries"])
app.include_router(modules_router, prefix="/modules", tags=["modules"])
app.include_router(permissions_router, prefix="/permissions", tags=["permissions"])
app.include_router(tickets_router, prefix="/tickets", tags=["tickets"])
app.include_router(ticket_messages_router, tags=["ticket_messages"])
app.include_router(ticket_attachments_router, tags=["ticket_attachments"])
app.include_router(hardware_inventory_router, prefix="/hardware", tags=["hardware"])
app.include_router(time_off_router, tags=["time_off"])
app.include_router(timesheet_router, tags=["timesheet"])
app.include_router(home_posts_router)  # /api/v1 prefix defined in router
app.include_router(catalogs_router, tags=["catalogs"])
app.include_router(notifications_router, prefix="/notifications", tags=["notifications"])
app.include_router(tenants_router, prefix="/tenants", tags=["tenants"])
app.include_router(auth_router, prefix="/auth", tags=["authentication"])
app.include_router(agreements_router, prefix="/agreements", tags=["agreements"])
app.include_router(customers_router, prefix="/customers", tags=["customers"])
app.include_router(customer_notes_router, tags=["customer_notes"])
app.include_router(customer_contacts_router, tags=["customer_contacts"])
app.include_router(customer_attachments_router, tags=["customer_attachments"])
app.include_router(inventory_router, prefix="/inventory", tags=["Inventory"])
app.include_router(expenses_router, prefix="/expenses", tags=["expenses"])
app.include_router(expense_receipts_router, prefix="/expenses", tags=["expense_receipts"])
app.include_router(expense_messages_router, prefix="/expenses", tags=["expense_messages"])

# IMPORTANT
# Must come first: /products/export and /products/bulk-imports would otherwise
# be captured by the /products/{product_id} route below.
app.include_router(product_bulk_imports_router, tags=["product_bulk_imports"])
app.include_router(products_router, prefix="/products", tags=["products"])
app.include_router(product_attachments_router, tags=["product_attachments"])
app.include_router(quotations_router)  # prefix already defined in router
app.include_router(quotation_items_router)
app.include_router(it_router)  # /it prefix defined in router
app.include_router(backups_router, prefix="/backups", tags=["backups"])
app.include_router(impersonation_router, prefix="/impersonation", tags=["impersonation"])


@app.get("/")
async def root():
    return RedirectResponse(url="/docs")


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


@app.get("/debug-auth")
async def debug_auth(current_user=Depends(AZURE_AUTH_SCHEME)):
    return {
        "message": "Authentication successful!",
        "user_info": {
            "name": getattr(current_user, "name", "N/A"),
            "email": getattr(current_user, "preferred_username", "N/A"),
            "oid": getattr(current_user, "oid", "N/A"),
        },
    }


@app.get("/debug-token")
async def debug_token(current_user: Employees = Depends(require_authentication)):
    return {
        "message": "Token validation successful!",
        "user": {
            "id": current_user.employee_id,
            "name": current_user.display_name,
            "email": current_user.email,
            "title": current_user.title,
            "azure_oid": current_user.azure_oid,
        },
    }
