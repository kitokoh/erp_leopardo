from fastapi import FastAPI
from contextlib import asynccontextmanager
import logging
import os
from . import templates
from . import documents
from . import auth as auth_router_module
from . import products # New import for the products router
from . import clients as clients_router_module # Client management (B2B customers)
from . import partners as partners_router_module # Partner management (suppliers, subcontractors)
from . import payments # Import for the payments router
from . import assets as assets_api_router # Import for the assets router
from . import employees # Import for the employees router
from . import leave # Import for the leave router
from . import performance # Import for the performance router
from . import employee_documents # Import for employee documents router
from . import hr_reports # Import for HR reports router
from . import recruitment as recruitment_router_module # Import for the recruitment router
from . import company_expenses_api # Import for the company expenses router
from . import company_factures_api # Import for the company factures router
from . import proformas as proformas_router_module # Proforma invoices (commercial offers)
from . import media as media_router_module # Media library (images, videos, links)
from . import reports as reports_router_module # Report configurations
from . import settings as settings_router_module # Application settings (key/value store)
from . import notes as notes_router_module # Document notes (default + per order document)
from . import internal_stock as internal_stock_router_module # Internal stock items
from . import referents as referents_router_module # Referents (clients acting as references)
from . import experience as experience_router_module # Experience records (portfolio)
from . import transporters as transporters_router_module # Transporters (logistics partners)
from app.calendar_module import api as calendar_api_router # Import for the calendar router
from .production import router as production_router # Production management (orders, steps, dependencies, milestones, KPIs)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Initialises the database before the API starts serving requests.

    Previously the API never initialised the SQLAlchemy engine/session factory:
    every endpoint that used `Depends(get_db)` failed with
    "Database session factory is not initialized" (HTTP 500). The desktop GUI
    did this in app.core.initializer, but that module imports PyQt5 and cannot
    be used headless, so the API does the minimal, GUI-free part here.
    """
    from app.core.config import CONFIG
    from app.db.session_manager import session_manager

    db_path = os.getenv("DATABASE_PATH") or CONFIG["database_path"]
    session_manager.initialize_engine_and_session(db_path)
    logging.getLogger(__name__).info("API database initialised at %s", db_path)

    # Seed the production statuses (Planning / En production / Livre for orders,
    # A faire / En cours / Termine for steps). Without them a production order
    # is created with a NULL status and the production dropdowns are empty.
    # The seeder is idempotent and never raises, so a failure here cannot stop
    # the API from starting.
    try:
        from app.db.seeders.production_status_seeder import seed_production_statuses
        session = session_manager.get_session()
        try:
            result = seed_production_statuses(db=session)
            logging.getLogger(__name__).info(
                "Production statuses ready (created=%s, existing=%s)",
                result.get("created"), result.get("existing"),
            )
        finally:
            session.close()
    except Exception as e:  # pragma: no cover - defensive
        logging.getLogger(__name__).warning("Production status seeding skipped: %s", e)

    yield


app = FastAPI(
    title="ClientDocManager API",
    description="API for managing clients, documents, and related functionalities.",
    version="0.1.0",
    lifespan=lifespan,
)

@app.get("/")
async def read_root():
    """
    Root endpoint for the API.
    Returns a welcome message.
    """
    return {"message": "Welcome to the ClientDocManager API"}

# Register the templates router
app.include_router(templates.router)
app.include_router(documents.router)
app.include_router(auth_router_module.router)
app.include_router(products.router) # Register the new products router
app.include_router(clients_router_module.router) # Register the clients router
app.include_router(partners_router_module.router) # Register the partners router
app.include_router(payments.router, prefix="/api/v1/payments", tags=["Payments Management"]) # Register the payments router
app.include_router(assets_api_router.router) # Register the assets router
app.include_router(employees.router) # Register the employees router
app.include_router(leave.router) # Register the leave router
app.include_router(performance.router) # Register the performance router
app.include_router(employee_documents.router) # Register employee documents router
app.include_router(hr_reports.router) # Register HR reports router
app.include_router(recruitment_router_module.router) # Register the recruitment router
app.include_router(company_expenses_api.router) # Register the company expenses router
app.include_router(company_factures_api.router) # Register the company factures router
app.include_router(proformas_router_module.router) # Register the proforma invoices router
app.include_router(media_router_module.router) # Register the media library router
app.include_router(reports_router_module.router) # Register the report configurations router
app.include_router(settings_router_module.router) # Register the application settings router
app.include_router(calendar_api_router.router) # Register the calendar router
app.include_router(notes_router_module.router) # Register the document notes router
app.include_router(internal_stock_router_module.router) # Register the internal stock router
app.include_router(referents_router_module.router) # Register the referents router
app.include_router(experience_router_module.router) # Register the experience router
app.include_router(transporters_router_module.router) # Register the transporters router
app.include_router(production_router) # Register the production management router

# Import and include the accounting router.
#
# The import used to be ``from accounting import api``, but the package lives at
# ``app/accounting``: the import always raised ModuleNotFoundError, the
# ``except ImportError`` swallowed it, and the whole accounting module (fiscal
# years, currencies, tax rates, chart of accounts, journal entries, financial
# statements, trial balance) was silently absent from the API. The correct
# module path is used now, and a genuine failure is logged as an error rather
# than hidden.
try:
    from app.accounting import api as accounting_api
    app.include_router(accounting_api.router) # The prefix "/accounting" is already in accounting_api.router
    print("INFO:     Accounting API router included.")
except ImportError as e:
    print(f"ERROR:    Accounting API router could not be imported: {e}")
except Exception as e:
    print(f"ERROR:    Failed to include Accounting API router: {e}")

# Further routers will be added here (for documents, auth, etc.)
