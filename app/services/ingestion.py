from app.core.config import DEFAULT_TENANT_ID
import hashlib
import json
import re
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import (
    Member, IngestRun, IngestFile, FieldProvenance,
    Claim, RejectedRow
)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def valid_phone(value) -> bool:
    if not value:
        return False
    digits = re.sub(r"\D", "", str(value))
    return len(digits) == 10 and len(set(digits)) > 1


def ingest_file(
    db: Session,
    path: str,
    source: str,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict:
    file_path = Path(path)
    raw = file_path.read_bytes()
    fingerprint = hashlib.sha256(raw).hexdigest()

    existing = db.scalar(
        select(IngestFile).where(
            IngestFile.tenant_id == tenant_id,
            IngestFile.source == source,
            IngestFile.sha256 == fingerprint,
        )
    )
    if existing:
        return {
            "status": "skipped_duplicate",
            "run_id": existing.run_id,
            "processed": 0,
            "rejected": 0,
        }

    payload = json.loads(raw)
    rows = payload.get("data", [])
    is_member = source == "members"
    event_time = payload.get("snapshot_date") if is_member else None

    run = IngestRun(
        tenant_id=tenant_id,
        source=source,
        status="processing",
    )
    db.add(run)
    db.flush()

    processed = 0
    rejected = 0

    try:
        for row_number, row in enumerate(rows, start=1):
            try:
                member_key = row.get("member_key")
                if not member_key:
                    raise ValueError("missing_member_key")

                if is_member:
                    if not event_time:
                        raise ValueError("missing_snapshot_date")

                    member = db.scalar(
                        select(Member).where(
                            Member.tenant_id == tenant_id,
                            Member.member_key == member_key,
                        )
                    )

                    if member is None:
                        member = Member(
                            tenant_id=tenant_id,
                            member_key=member_key,
                            data={},
                        )
                        db.add(member)
                        db.flush()

                    incoming_time = str(event_time)
                    data = dict(member.data or {})

                    for field, value in row.items():
                        if field == "member_key":
                            continue

                        provenance = db.scalar(
                            select(FieldProvenance).where(
                                FieldProvenance.tenant_id == tenant_id,
                                FieldProvenance.member_key == member_key,
                                FieldProvenance.field_name == field,
                            )
                        )

                        value_hash = sha256(json.dumps(
                            value, sort_keys=True, default=str
                        ))

                        should_update = provenance is None
                        conflict = False

                        if provenance:
                            current_time = provenance.event_time
                            if incoming_time > current_time:
                                should_update = True
                            elif incoming_time == current_time:
                                if provenance.value_hash != value_hash:
                                    conflict = True
                                    provenance.conflict = True
                                should_update = False

                        if should_update:
                            data[field] = value

                            if provenance is None:
                                provenance = FieldProvenance(
                                    tenant_id=tenant_id,
                                    member_key=member_key,
                                    field_name=field,
                                    event_time=incoming_time,
                                    source=source,
                                    value_hash=value_hash,
                                )
                                db.add(provenance)
                            else:
                                provenance.event_time = incoming_time
                                provenance.source = source
                                provenance.value_hash = value_hash
                                provenance.conflict = False

                    member.data = data
                    member.risk_tier = data.get("risk_tier")
                    member.care_manager_id = data.get("care_manager")
                    member.outreach_consent = data.get(
                        "outreach_consent", "unknown"
                    )
                    member.deceased_date = data.get("deceased_date")
                    member.phone_valid = valid_phone(data.get("phone"))

                else:
                    required = ("code", "service_date", "received_date", "note")
                    if any(not row.get(key) for key in required):
                        raise ValueError("missing_claim_field")

                    claim_payload = {
                        key: row.get(key)
                        for key in (
                            "member_key", "code", "service_date",
                            "received_date", "note"
                        )
                    }
                    claim_hash = sha256(json.dumps(
                        claim_payload, sort_keys=True
                    ))

                    exists = db.scalar(
                        select(Claim.id).where(
                            Claim.tenant_id == tenant_id,
                            Claim.claim_hash == claim_hash,
                        )
                    )
                    if not exists:
                        db.add(Claim(
                            tenant_id=tenant_id,
                            claim_hash=claim_hash,
                            **claim_payload,
                        ))

                        if row["note"] == "closes_gap":
                            member = db.scalar(
                                select(Member).where(
                                    Member.tenant_id == tenant_id,
                                    Member.member_key == member_key,
                                )
                            )
                            if member:
                                data = dict(member.data or {})
                                gaps = list(data.get("open_gaps") or [])
                                if row["code"] in gaps:
                                    data["open_gaps"] = [
                                        gap for gap in gaps
                                        if gap != row["code"]
                                    ]
                                    member.data = data

                processed += 1

            except (ValueError, TypeError, KeyError):
                rejected += 1
                db.add(RejectedRow(
                    run_id=run.id,
                    row_number=row_number,
                    reason="invalid_or_incomplete_record",
                ))

        run.processed_count = processed
        run.rejected_count = rejected
        run.status = "completed"

        db.add(IngestFile(
            tenant_id=tenant_id,
            source=source,
            sha256=fingerprint,
            run_id=run.id,
        ))
        db.commit()

        return {
            "status": "completed",
            "run_id": run.id,
            "processed": processed,
            "rejected": rejected,
        }

    except Exception:
        db.rollback()
        raise
