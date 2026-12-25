import os

APP_NAME = os.getenv("APP_NAME", "Juniper Health Service")
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "sqlite:///./juniper_health.db"
)
DEFAULT_TENANT_ID = os.getenv("DEFAULT_TENANT_ID", "juniper-hills")

PRIORITY_RISK_WEIGHT = int(os.getenv("PRIORITY_RISK_WEIGHT", "20"))
PRIORITY_GAP_WEIGHT = int(os.getenv("PRIORITY_GAP_WEIGHT", "10"))
MAX_SCORED_GAPS = int(os.getenv("MAX_SCORED_GAPS", "5"))

ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "local-development-key")

SMS_MESSAGE_TEMPLATE_ID = os.getenv("SMS_MESSAGE_TEMPLATE_ID", "CALL_CARE_TEAM")
