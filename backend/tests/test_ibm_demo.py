"""The interview demo seeder (scripts/ibm_demo.py): consistent figures, clearly
marked sample rows, and none of the live tickets the presenter uploads."""
import hashlib
import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import db as db_module
from app.config import settings
from app.db import enforce_references
from app.models import Project, Ticket, User
from app.services import storage

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ibm_demo.py"
spec = importlib.util.spec_from_file_location("ibm_demo", SCRIPT)
ibm_demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ibm_demo)


def test_seeded_rows_are_consistent_and_exclude_live_tickets():
    rows = ibm_demo.seeded_rows()
    assert 20 <= len(rows) <= 30
    assert rows == ibm_demo.seeded_rows()  # same data on every reset
    assert not {r["ticket_number"] for r in rows} & ibm_demo.LIVE_TICKETS
    assert len({r["ticket_number"] for r in rows}) == len(rows)
    assert {r["material"] for r in rows} == {"#53 Stone", "#8 Stone"}
    assert {r["job_location"] for r in rows} == set(ibm_demo.SITES)
    for r in rows:
        assert r["delivery_date"].year == 2026 and r["delivery_date"].month == 11 and r["delivery_date"].day < 16
        assert Decimal(r["gross_lb"] - r["tare_lb"]) / 2000 == r["net_tons"]
        assert r["net_tons"] == r["net_tons"].quantize(Decimal("0.001"))
        assert r["cost"] == (r["net_tons"] * r["unit_price"]).quantize(Decimal("0.01"))


@pytest.fixture()
def demo_session(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    enforce_references(engine)
    db_module.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(db_module, "SessionLocal", Session)
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    monkeypatch.setattr(ibm_demo, "SCALE_CSV", tmp_path / "scale.csv")
    return Session


def test_seed_marks_sample_rows_and_stores_real_files(demo_session):
    ibm_demo.seed()
    rows = ibm_demo.seeded_rows()
    with demo_session() as db:
        project = db.scalar(select(Project))
        assert "Demo" in project.name and "SAMPLE" in project.description
        approver = db.scalar(select(User).where(User.username == ibm_demo.SEEDED_APPROVER[0]))
        assert approver.active is False and approver.display_name.startswith("SAMPLE")
        tickets = db.scalars(select(Ticket)).all()
        assert len(tickets) == len(rows)
        assert all(t.status == "verified" and t.verified_by_user_id == approver.id for t in tickets)
        assert all(t.raw_extraction is None for t in tickets)  # never presented as model output
        assert db.scalar(select(func.sum(Ticket.approved_cost))) == sum(r["cost"] for r in rows)
        assert db.scalar(select(func.count()).where(Ticket.number_key.in_(ibm_demo.LIVE_TICKETS))) == 0
        store = storage.current()
        for t in tickets:
            assert hashlib.sha256(store.read(t.crop_path)).hexdigest() == t.crop_sha256
    assert (ibm_demo.SCALE_CSV).read_text().count("SAMPLE - fictional seeded record") == len(rows)
