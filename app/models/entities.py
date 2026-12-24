from datetime import datetime, timezone

from sqlalchemy import (
    String, Integer, DateTime, JSON,
    Boolean, UniqueConstraint, Index
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class Member(Base):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), nullable=False)
    member_key: Mapped[str] = mapped_column(String(100), nullable=False)

    data: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    risk_tier: Mapped[int | None] = mapped_column(Integer)
    care_manager_id: Mapped[str | None] = mapped_column(String(100))
    outreach_consent: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unknown"
    )
    deceased_date: Mapped[str | None] = mapped_column(String(30))
    phone_valid: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow,
        onupdate=utcnow, nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "member_key", name="uq_tenant_member"
        ),
        Index(
            "ix_members_tenant_care_manager",
            "tenant_id", "care_manager_id"
        ),
    )


class IngestRun(Base):
    __tablename__ = "ingest_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    processed_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
