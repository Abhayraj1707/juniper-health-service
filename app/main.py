import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import APP_NAME, ENVIRONMENT, ADMIN_API_KEY
from app.core.database import Base, engine, get_db
from app.models import entities  # Register database models


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

logger = logging.getLogger("juniper")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if ENVIRONMENT != "development" and (ADMIN_API_KEY == "local-development-key" or len(ADMIN_API_KEY) < 32):
        raise RuntimeError("Production requires a strong ADMIN_API_KEY of at least 32 characters")
    Base.metadata.create_all(bind=engine)
    logger.info("application_started")
    yield
    logger.info("application_stopped")


app = FastAPI(title=APP_NAME, lifespan=lifespan)

@app.get("/")
def root():
    return {
        "service": APP_NAME,
        "status": "running",
        "docs": "/docs",
        "health": "/health",
        "readiness": "/ready",
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "connected"}
    except Exception:
        logger.exception("database_readiness_check_failed")
        raise HTTPException(status_code=503, detail="Service not ready")


from app.api import router as ingestion_router
app.include_router(ingestion_router)
