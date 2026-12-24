import os

APP_NAME = os.getenv("APP_NAME", "Juniper Health Service")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///./juniper_health.db"
)
DEFAULT_TENANT_ID = os.getenv("DEFAULT_TENANT_ID", "juniper-hills")
