import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.entities import Member, IngestFile
from app.services.ingestion import ingest_file


def test_ingestion_and_replay(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine, autoflush=False)

    payload = {
        "snapshot_date": "2026-12-15",
        "data": [{
            "member_key": "TEST-001",
            "first_name": "Test",
            "risk_tier": 1,
            "care_manager": "Test Manager",
            "open_gaps": ["CBP"],
            "outreach_consent": "granted",
            "phone": "5551234567",
            "deceased_date": None,
        }],
    }

    file_path = tmp_path / "members.json"
    file_path.write_text(json.dumps(payload))

    with TestSession() as db:
        first = ingest_file(db, str(file_path), "members", "test-tenant")
        second = ingest_file(db, str(file_path), "members", "test-tenant")

        assert first["processed"] == 1
        assert second["status"] == "skipped_duplicate"

        member = db.query(Member).filter_by(
            tenant_id="test-tenant", member_key="TEST-001"
        ).one()

        assert member.risk_tier == 1
        assert member.data["open_gaps"] == ["CBP"]
        assert db.query(IngestFile).filter_by(
            tenant_id="test-tenant"
        ).count() == 1

    test_engine.dispose()


def test_older_snapshot_does_not_overwrite_newer(tmp_path):
    test_engine = create_engine(f"sqlite:///{tmp_path / 'event-time.db'}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine, autoflush=False)

    def payload(date, name, risk, manager, gaps, consent, phone):
        return {
            "snapshot_date": date,
            "data": [{
                "member_key": "TIME-TEST-001",
                "first_name": name,
                "risk_tier": risk,
                "care_manager": manager,
                "open_gaps": gaps,
                "outreach_consent": consent,
                "phone": phone,
                "deceased_date": None,
            }],
        }

    newer_path = tmp_path / "newer.json"
    older_path = tmp_path / "older.json"

    newer_path.write_text(json.dumps(payload(
        "2026-12-20", "Newer", 1, "Manager A",
        ["CBP"], "granted", "5551234567"
    )))
    older_path.write_text(json.dumps(payload(
        "2026-12-10", "Older", 3, "Manager B",
        ["COL-E"], "unknown", "5559876543"
    )))

    with TestSession() as db:
        ingest_file(db, str(newer_path), "members", "event-time-tenant")
        ingest_file(db, str(older_path), "members", "event-time-tenant")

        member = db.query(Member).filter_by(
            tenant_id="event-time-tenant",
            member_key="TIME-TEST-001",
        ).one()

        assert member.data["first_name"] == "Newer"
        assert member.risk_tier == 1
        assert member.care_manager_id == "Manager A"
        assert member.outreach_consent == "granted"

    test_engine.dispose()


def test_worklist_priority_and_suppression():
    from uuid import uuid4
    from app.api import worklist

    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine)
    suffix = uuid4().hex[:8]
    manager = f"Test Manager {suffix}"

    with TestSession() as db:
        db.add_all([
            Member(
                tenant_id="juniper-hills",
                member_key=f"ELIGIBLE-{suffix}",
                data={"open_gaps": ["CBP", "COL-E"]},
                risk_tier=1,
                care_manager_id=manager,
                outreach_consent="granted",
                deceased_date=None,
                phone_valid=True,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key=f"NO-CONSENT-{suffix}",
                data={"open_gaps": ["CBP"]},
                risk_tier=1,
                care_manager_id=manager,
                outreach_consent="unknown",
                deceased_date=None,
                phone_valid=True,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key=f"INVALID-PHONE-{suffix}",
                data={"open_gaps": ["CBP"]},
                risk_tier=1,
                care_manager_id=manager,
                outreach_consent="granted",
                deceased_date=None,
                phone_valid=False,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key=f"DECEASED-{suffix}",
                data={"open_gaps": ["CBP"]},
                risk_tier=1,
                care_manager_id=manager,
                outreach_consent="granted",
                deceased_date="2026-01-01",
                phone_valid=True,
            ),
        ])
        db.commit()

        result = worklist(manager, db=db)

        assert result["eligible_count"] == 1
        assert result["suppressed_count"] == 3
        assert result["worklist"][0]["priority_score"] == 100
        assert result["worklist"][0]["open_gaps"] == ["CBP", "COL-E"]


def test_lumenfield_sms_export():
    import asyncio
    from app.api import export_lumenfield_sms
    from app.models.entities import ExportAudit

    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine)

    with TestSession() as db:
        db.add_all([
            Member(
                tenant_id="juniper-hills",
                member_key="SMS-001",
                data={
                    "first_name": "Alex",
                    "phone": "5551234567",
                    "preferred_language": "en",
                    "open_gaps": ["CBP"],
                },
                outreach_consent="granted",
                deceased_date=None,
                phone_valid=True,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key="SMS-002",
                data={"first_name": "Opted", "phone": "5551234568"},
                outreach_consent="revoked",
                deceased_date=None,
                phone_valid=True,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key="SMS-003",
                data={"first_name": "Deceased", "phone": "5551234569"},
                outreach_consent="granted",
                deceased_date="2026-01-01",
                phone_valid=True,
            ),
            Member(
                tenant_id="juniper-hills",
                member_key="SMS-004",
                data={
                    "first_name": "Invalid",
                    "phone": "5551234570",
                    "preferred_language": "en",
                },
                outreach_consent="granted",
                deceased_date=None,
                phone_valid=False,
            ),
        ])
        db.commit()

        response = export_lumenfield_sms(db)
        content = asyncio.run(_read_streaming_response(response))

        lines = content.decode("utf-8").strip().splitlines()
        assert lines[0] == (
            "member_key,first_name,phone,preferred_language,message_template_id"
        )
        assert len(lines) == 2
        assert "SMS-001,Alex,+15551234567,en,CALL_CARE_TEAM" in lines[1]
        assert "open_gaps" not in content.decode("utf-8")
        assert response.headers["cache-control"] == "no-store"
        assert db.query(ExportAudit).count() == 1
        audit = db.query(ExportAudit).one()
        assert audit.exported_count == 1
        assert audit.suppressed_count == 3

    test_engine.dispose()


async def _read_streaming_response(response):
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk if isinstance(chunk, bytes) else chunk.encode())
    return b"".join(chunks)
