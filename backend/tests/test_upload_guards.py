"""Mission 03: refuse at upload what would only fail, or be read twice, later.

- A ticket PDF over the page or pixel limit is refused when it's uploaded, with the worker's
  own words, instead of being stored, queued and failed minutes later.
- The exact same file already in one of the company's batches is refused, naming the batch:
  reading it again costs an AI read per ticket and fills the queue with duplicates. A file
  whose earlier upload failed can be sent again, and other companies are unaffected.
"""
from app.auth import current_user
from app.config import settings
from app.main import app
from app.models import Organization, UploadedFile, User
from app.routers import api as api_module

from .sample_data import TICKETS, make_page, make_pdf


def _upload(client, *files, layout="grid_2x2", mode="manual"):
    return client.post("/api/batches", data={"layout": layout, "intake_mode": mode},
                       files=[("files", (name, data, "application/pdf")) for name, data in files])


def _batches(client):
    return client.get("/api/batches").json()


def test_a_pdf_over_the_page_limit_is_refused_at_upload(client, monkeypatch):
    monkeypatch.setattr(settings, "max_pdf_pages", 2)
    pdf = make_pdf([make_page(TICKETS)] * 3)
    r = _upload(client, ("long-scan.pdf", pdf))
    assert r.status_code == 400
    assert "long-scan.pdf: PDF contains 3 pages; the per-file limit is 2" in r.json()["detail"]
    assert "no files were processed" in r.json()["detail"]
    assert _batches(client) == []  # nothing stored, nothing queued


def test_a_pdf_over_the_pixel_limit_is_refused_at_upload(client, monkeypatch):
    monkeypatch.setattr(settings, "max_total_pdf_pixels", 1_000_000)
    r = _upload(client, ("big.pdf", make_pdf([make_page(TICKETS)] * 2)))
    assert r.status_code == 400 and "PDF is too large to process safely" in r.json()["detail"]
    assert _batches(client) == []


def test_a_pdf_within_the_limits_still_uploads(client, monkeypatch):
    monkeypatch.setattr(settings, "max_pdf_pages", 2)
    assert _upload(client, ("scan.pdf", make_pdf([make_page(TICKETS)] * 2))).status_code == 200


def test_the_same_file_uploaded_again_is_refused_and_names_the_batch(client):
    pdf = make_pdf([make_page(TICKETS)])
    first = _upload(client, ("monday.pdf", pdf))
    assert first.status_code == 200
    again = _upload(client, ("monday-again.pdf", pdf))
    assert again.status_code == 409
    assert again.json()["detail"] == f"Already uploaded; no files were processed. monday-again.pdf is already in batch #{first.json()['id']}"
    assert len(_batches(client)) == 1


def test_one_repeated_file_refuses_the_whole_upload(client):
    page = make_page(TICKETS)
    old = make_pdf([page])
    _upload(client, ("old.pdf", old))
    r = _upload(client, ("new.pdf", make_pdf([page, page])), ("old-copy.pdf", old))
    assert r.status_code == 409 and "old-copy.pdf is already in batch" in r.json()["detail"]
    assert len(_batches(client)) == 1  # the new file wasn't stored either: all or nothing


def test_the_same_file_twice_in_one_upload_is_refused(client):
    pdf = make_pdf([make_page(TICKETS)])
    r = _upload(client, ("a.pdf", pdf), ("b.pdf", pdf))
    assert r.status_code == 400 and "b.pdf and a.pdf are the same file" in r.json()["detail"]
    assert _batches(client) == []


def test_a_file_whose_upload_failed_can_be_sent_again(client):
    pdf = make_pdf([make_page(TICKETS)])
    _upload(client, ("scan.pdf", pdf))
    with api_module.SessionLocal() as db:
        db.query(UploadedFile).update({UploadedFile.status: "failed"})
        db.commit()
    assert _upload(client, ("scan.pdf", pdf)).status_code == 200


def test_another_company_can_upload_the_same_file(client):
    pdf = make_pdf([make_page(TICKETS)])
    assert _upload(client, ("scan.pdf", pdf)).status_code == 200
    with api_module.SessionLocal() as db:
        db.add(Organization(id=2, name="Other Company"))
        db.add(User(id=2, organization_id=2, username="other-owner", password_hash="x", active=True, role="owner"))
        db.commit()
    app.dependency_overrides[current_user] = lambda: User(
        id=2, organization_id=2, username="other-owner", password_hash="x", active=True, role="owner", must_change_password=False)
    r = _upload(client, ("scan.pdf", pdf))
    assert r.status_code == 200
    assert [b["id"] for b in _batches(client)] == [r.json()["id"]]  # and it sees only its own
