"""DEMO_MODE: only the designated scan gets prepared results, they are marked simulated,
and everything after extraction (review, approval, totals) is the normal workflow."""
import hashlib
from decimal import Decimal

import pytest

from app.config import Settings, configuration_problems, settings
from app.services import demo_extraction

from .sample_data import make_scan_pdf


class ExtractorNotExpected:
    def __init__(self):
        self.calls = 0

    def extract(self, image):
        self.calls += 1
        raise AssertionError("the designated demo scan must not reach the real reader")


@pytest.fixture()
def designated(monkeypatch):
    """Stand the test scan in for the designated PDF, with no wait."""
    pdf = make_scan_pdf()
    monkeypatch.setattr(demo_extraction, "DEMO_PDF_SHA256", hashlib.sha256(pdf).hexdigest())
    monkeypatch.setattr(demo_extraction, "DELAY_SECONDS", 0)
    return pdf


def _upload(client, pdf, name="scan.pdf"):
    batch = client.post("/api/batches", data={"layout": "grid_2x2"}, files=[("files", (name, pdf, "application/pdf"))])
    assert batch.status_code in (200, 201), batch.text
    return client.get(f"/api/batches/{batch.json()['id']}/tickets").json()


def test_designated_scan_gets_prepared_results_marked_simulated(client, monkeypatch, designated):
    from app.models import Ticket
    from app.routers import api as api_module

    monkeypatch.setattr(settings, "demo_mode", True)
    reader = ExtractorNotExpected()
    monkeypatch.setattr(api_module, "get_extractor", lambda: reader)
    client.post("/api/suppliers", json={"name": "Wabash Ridge Aggregates"})

    tickets = _upload(client, designated)
    assert reader.calls == 0
    assert [t["ticket_number"] for t in tickets] == ["WR-41025", "WR-41026", "WR-41027", "WR-41028"]
    assert [t["job_location"] for t in tickets] == ["Data Center", "Research Triangle Park", "Poughkeepsie Campus", "Research Center"]
    assert {t["supplier"] for t in tickets} == {"Wabash Ridge Aggregates"}
    assert {t["delivery_date"] for t in tickets} == {"2026-11-20"}
    assert sum(Decimal(t["tonnage"]) for t in tickets) == Decimal("90.75")
    assert all(t["status"] == "needs_review" for t in tickets)  # a person still accepts each one
    assert tickets[0]["as_read"]["ticket_number"] == "WR-41025"

    with api_module.SessionLocal() as db:
        raws = [t.raw_extraction for t in db.query(Ticket).order_by(Ticket.position)]
    assert all(r["simulated"] is True and "not a Gemini call" in r["source"] for r in raws)
    assert [(r["quarry"], r["truck_number"]) for r in raws] == [("North", "412"), ("East", "589"), ("South", "217"), ("West", "304")]
    for values in demo_extraction.PREPARED.values():
        assert values["gross_lb"] - values["tare_lb"] == values["net_lb"]
        assert Decimal(values["net_lb"]) / 2000 == Decimal(values["tonnage"])

    # The normal edit and approval path, unchanged. (The date is edited so this test
    # doesn't depend on today: before Nov 20, 2026 the real date is flagged as future.)
    first = tickets[0]
    edited = client.patch(f"/api/tickets/{first['id']}", json={"delivery_date": "2026-11-02"})
    assert edited.status_code == 200, edited.text
    approved = client.post(f"/api/tickets/{first['id']}/verify", headers={"If-Match": edited.json()["revision"]})
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "verified"


@pytest.mark.parametrize("demo_mode, environment, other_file", [
    (False, "development", False),   # demo off: even the designated scan goes to the real reader
    (True, "development", True),     # demo on: any other scan goes to the real reader
    (True, "production", False),     # never in production
])
def test_everything_else_goes_to_the_real_reader(client, monkeypatch, designated, demo_mode, environment, other_file):
    from app.routers import api as api_module
    from .conftest import FixtureExtractor

    monkeypatch.setattr(settings, "demo_mode", demo_mode)
    monkeypatch.setattr(settings, "ticketflow_env", environment)
    reader = FixtureExtractor()
    monkeypatch.setattr(api_module, "get_extractor", lambda: reader)
    pdf = designated + b"\n% another file" if other_file else designated

    tickets = _upload(client, pdf)
    assert reader.calls == len(tickets) > 0
    assert not any(t["ticket_number"].startswith("WR-") for t in tickets)


def test_production_refuses_demo_mode():
    base = dict(ticketflow_env="production", database_url="postgresql://db/x", session_secure_cookie=True,
                cors_origins=["https://app.example.com"], trusted_hosts=["api.example.com"])
    assert not configuration_problems(Settings(**base, demo_mode=False))
    assert any("DEMO_MODE" in p for p in configuration_problems(Settings(**base, demo_mode=True)))
