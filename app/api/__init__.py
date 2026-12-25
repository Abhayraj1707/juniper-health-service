import hmac
import csv
import io
import re
import tempfile
from app.core.config import PRIORITY_RISK_WEIGHT, PRIORITY_GAP_WEIGHT, MAX_SCORED_GAPS, ADMIN_API_KEY, DEFAULT_TENANT_ID, SMS_MESSAGE_TEMPLATE_ID
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Header, File, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.services.ingestion import ingest_file

def require_admin_key(x_admin_key: str = Header(default="")):
    if not hmac.compare_digest(x_admin_key, ADMIN_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key")


router = APIRouter(
    prefix="/admin",
    tags=["ingestion"],
    dependencies=[Depends(require_admin_key)],
)

@router.post("/ingest/upload")
async def ingest_upload(
    source: str,
    upload: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if source not in {"members", "claims"}:
        raise HTTPException(status_code=400, detail="source must be members or claims")

    temp_path = None
    total_bytes = 0
    try:
        with tempfile.NamedTemporaryFile(
            prefix="juniper-ingest-", suffix=".json", delete=False
        ) as temp:
            temp_path = Path(temp.name)
            while chunk := await upload.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > 25 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Upload exceeds 25 MB limit")
                temp.write(chunk)

        return ingest_file(db, str(temp_path), source)
    except HTTPException:
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=400, detail="Unable to ingest uploaded JSON")
    finally:
        await upload.close()
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)



@router.post("/ingest")
def ingest(
    source: str,
    db: Session = Depends(get_db),
):
    files = {
        "members_page_1": ("data/members_page_1.json", "members"),
        "members_page_2": ("data/members_page_2.json", "members"),
        "claims": ("data/recent_claims.json", "claims"),
    }

    if source not in files:
        raise HTTPException(
            status_code=400,
            detail="source must be members_page_1, members_page_2, or claims",
        )

    path, source_type = files[source]

    if not Path(path).is_file():
        raise HTTPException(status_code=404, detail="Import file not found")

    try:
        return ingest_file(db, path, source_type)
    except Exception:
        raise HTTPException(status_code=500, detail="Ingestion failed")


from typing import Optional
from uuid import uuid4
from pydantic import BaseModel, Field
from sqlalchemy import func, select, desc
from app.models.entities import Member, Claim, IngestRun, RejectedRow, OutreachOutcome, ExportAudit


class LookupRequest(BaseModel):
    member_key: str


class OutcomeRequest(BaseModel):
    member_key: str
    outcome: str
    idempotency_key: str = Field(default_factory=lambda: str(uuid4()))
    notes: Optional[str] = None


@router.post("/members/lookup")
def lookup_member(body: LookupRequest, db: Session = Depends(get_db)):
    member = db.scalar(select(Member).where(
        Member.tenant_id == DEFAULT_TENANT_ID,
        Member.member_key == body.member_key
    ))
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    return {
        "member": member.data,
        "phone_valid": member.phone_valid,
        "outreach_eligible": (
            member.outreach_consent == "granted"
            and not member.deceased_date
            and member.phone_valid
        ),
    }


@router.get("/members")
def search_members(
    care_manager: Optional[str] = None,
    consent: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    limit = min(max(limit, 1), 500)
    query = select(Member).where(Member.tenant_id == DEFAULT_TENANT_ID)

    if care_manager:
        query = query.where(Member.care_manager_id == care_manager)
    if consent:
        query = query.where(Member.outreach_consent == consent)

    total = db.scalar(select(func.count()).select_from(query.subquery()))
    members = db.scalars(query.offset(offset).limit(limit)).all()
    return {
        "count": total,
        "members": [
            {
                "member_key": m.member_key,
                "care_manager": m.care_manager_id,
                "risk_tier": m.risk_tier,
                "open_gaps": (m.data or {}).get("open_gaps", []),
                "outreach_consent": m.outreach_consent,
                "phone_valid": m.phone_valid,
                "deceased": bool(m.deceased_date),
            }
            for m in members
        ],
    }


@router.get("/worklist/{care_manager}")
def worklist(
    care_manager: str,
    limit: int = 100,
    db: Session = Depends(get_db),
):
    members = db.scalars(
        select(Member).where(
            Member.tenant_id == DEFAULT_TENANT_ID,
            Member.care_manager_id == care_manager,
        )
    ).all()

    candidates = []
    suppressed = 0

    for member in members:
        data = member.data or {}
        eligible = (
            member.outreach_consent == "granted"
            and not member.deceased_date
            and member.phone_valid
        )

        if not eligible:
            suppressed += 1
            continue

        gaps = data.get("open_gaps") or []
        risk = member.risk_tier or 4
        score = (
            (5 - risk) * PRIORITY_RISK_WEIGHT
            + min(len(gaps), MAX_SCORED_GAPS) * PRIORITY_GAP_WEIGHT
        )

        candidates.append({
            "member_key": member.member_key,
            "risk_tier": risk,
            "open_gaps": gaps,
            "priority_score": score,
            "appointment_within_14_days": None,
        })

    candidates.sort(key=lambda item: (-item["priority_score"], item["member_key"]))

    return {
        "care_manager": care_manager,
        "eligible_count": len(candidates),
        "suppressed_count": suppressed,
        "worklist": candidates[:min(max(limit, 1), 500)],
    }


@router.post("/outcomes")
def record_outcome(body: OutcomeRequest, db: Session = Depends(get_db)):
    member = db.scalar(select(Member).where(
        Member.tenant_id == DEFAULT_TENANT_ID,
        Member.member_key == body.member_key
    ))
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")

    if (
        member.outreach_consent != "granted"
        or member.deceased_date
        or not member.phone_valid
    ):
        raise HTTPException(
            status_code=403,
            detail="Member is not eligible for outreach",
        )

    existing = db.scalar(select(OutreachOutcome).where(
        OutreachOutcome.tenant_id == DEFAULT_TENANT_ID,
        OutreachOutcome.idempotency_key == body.idempotency_key
    ))
    if existing:
        return {"status": "already_recorded", "outcome_id": existing.id}

    record = OutreachOutcome(
        tenant_id=DEFAULT_TENANT_ID,
        member_key=body.member_key,
        idempotency_key=body.idempotency_key,
        outcome=body.outcome,
        notes=body.notes,
    )
    db.add(record)
    try:
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="Outcome write conflict")

    return {"status": "recorded", "outcome_id": record.id}


@router.get("/status")
def ingestion_status(db: Session = Depends(get_db)):
    runs = db.scalars(
        select(IngestRun)
        .where(IngestRun.tenant_id == DEFAULT_TENANT_ID)
        .order_by(desc(IngestRun.id))
    ).all()

    member_count = db.scalar(select(func.count(Member.id)).where(
        Member.tenant_id == DEFAULT_TENANT_ID
    ))
    claim_count = db.scalar(select(func.count(Claim.id)).where(
        Claim.tenant_id == DEFAULT_TENANT_ID
    ))
    rejected_count = db.scalar(
        select(func.count(RejectedRow.id))
        .join(IngestRun, RejectedRow.run_id == IngestRun.id)
        .where(IngestRun.tenant_id == DEFAULT_TENANT_ID)
    )

    return {
        "members": member_count,
        "claims": claim_count,
        "rejected_rows": rejected_count,
        "ingest_runs": [
            {
                "run_id": r.id,
                "source": r.source,
                "status": r.status,
                "processed": r.processed_count,
                "rejected": r.rejected_count,
            }
            for r in runs
        ],
    }


@router.get("/exports/lumenfield-sms.csv")
def export_lumenfield_sms(db: Session = Depends(get_db)):
    """Generate the minimum-necessary Lumenfield SMS outreach CSV."""

    members = db.scalars(
        select(Member)
        .where(Member.tenant_id == DEFAULT_TENANT_ID)
        .order_by(Member.member_key)
    ).all()

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([
        "member_key",
        "first_name",
        "phone",
        "preferred_language",
        "message_template_id",
    ])

    exported_count = 0
    suppressed_count = 0

    for member in members:
        data = member.data or {}

        if member.outreach_consent != "granted" or member.deceased_date:
            suppressed_count += 1
            continue

        if not member.phone_valid:
            suppressed_count += 1
            continue

        raw_phone = str(data.get("phone") or "").strip()
        digits = re.sub(r"\D", "", raw_phone)

        # Accept E.164 numbers or normalize 10-digit US numbers.
        if re.fullmatch(r"\+[1-9]\d{7,14}", raw_phone):
            phone = raw_phone
        elif re.fullmatch(r"\d{10}", digits) and not raw_phone.startswith("+"):
            phone = "+1" + digits
        else:
            suppressed_count += 1
            continue

        first_name = str(data.get("first_name") or "").strip()
        language = str(data.get("preferred_language") or "").strip().lower()

        # Do not export incomplete or unsupported vendor fields.
        if not first_name or language not in {"en", "es"}:
            suppressed_count += 1
            continue

        writer.writerow([
            member.member_key,
            first_name,
            phone,
            language,
            SMS_MESSAGE_TEMPLATE_ID,
        ])
        exported_count += 1

    audit = ExportAudit(
        tenant_id=DEFAULT_TENANT_ID,
        export_type="lumenfield_sms",
        exported_count=exported_count,
        suppressed_count=suppressed_count,
    )
    db.add(audit)
    db.commit()

    output.seek(0)
    headers = {
        "Content-Disposition": 'attachment; filename="lumenfield_sms.csv"',
        "Cache-Control": "no-store",
        "X-Export-Run-Id": str(audit.id),
        "X-Exported-Count": str(exported_count),
        "X-Suppressed-Count": str(suppressed_count),
    }
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers=headers,
    )
