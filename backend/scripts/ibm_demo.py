"""Isolated, repeatable interview demo: "IBM Infrastructure Development — Demo".

Everything lives in backend/demo_workspace/ (its own SQLite file and its own
document folder). This script never opens backend/ticketflow.db or backend/storage,
and reset only ever deletes inside demo_workspace/.

All names are fictional sample data: Wabash Ridge Construction (contractor),
IBM (sample customer), Wabash Ridge Aggregates (supplier). Seeded records are
historical, already-approved deliveries from early November 2026. The four live
tickets WR-41025..WR-41028 are deliberately NOT seeded: they are uploaded and read
live during the demo.

Usage (from backend/, with the venv active):
    python scripts/ibm_demo.py reset     # stop the demo API + worker first
    python scripts/ibm_demo.py check     # counts, totals, and live-ticket status
    python scripts/ibm_demo.py env       # prints the exports for the demo terminals
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import random
import secrets
import shutil
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
DEMO_DIR = BACKEND / "demo_workspace"
DB_PATH = DEMO_DIR / "ibm-demo.db"
FILES_DIR = DEMO_DIR / "files"
SCALE_CSV = DEMO_DIR / "ibm-demo-seeded-scale-tickets.csv"
DATABASE_URL = f"sqlite:///{DB_PATH}"

sys.path.insert(0, str(BACKEND))

COMPANY = "Wabash Ridge Construction (SAMPLE)"
SUPPLIER = "Wabash Ridge Aggregates"
PROJECT_CODE = "IBM-DEMO"
PROJECT_NAME = "IBM Infrastructure Development — Demo"
PROJECT_NOTE = ("SAMPLE / DEMO DATA ONLY. Fictional contractor (Wabash Ridge Construction), fictional sample "
                "customer (IBM) and fictional supplier (Wabash Ridge Aggregates). Seeded history covers "
                "Nov 2-13, 2026 and is marked 'SAMPLE DATA (seeded history)'. Tickets WR-41025 to WR-41028 "
                "are not seeded; they are uploaded and read live.")
PRESENTER = ("demo-presenter", "Demo Presenter", "demo-presenter")
SEEDED_APPROVER = ("sample-data", "SAMPLE DATA (seeded history)")
SEEDED_FILE_PREFIX = "SAMPLE-seeded-history"

# Illustrative prices only, per short ton.
MATERIALS = {"#53 Stone": Decimal("18.7500"), "#8 Stone": Decimal("22.4000")}
QUARRIES = ["Riverbend Quarry", "Limestone Hill Quarry"]
# Job/delivery sites: keep in step with the four handwritten live tickets.
SITES = [
    "Data Center",               # WR-41025
    "Research Triangle Park",    # WR-41026
    "Poughkeepsie Campus",       # WR-41027
    "Research Center",           # WR-41028
]
LIVE_TICKETS = {"WR-41025", "WR-41026", "WR-41027", "WR-41028"}
FIRST_SEEDED_NUMBER = 40987
SEEDED_COUNT = 24
SEED = 41  # same records on every reset


def seeded_rows() -> list[dict]:
    """Deterministic, mathematically consistent scale tickets (lb in, short tons out)."""
    rng = random.Random(SEED)
    workdays = [d for d in (date(2026, 11, 2) + timedelta(days=i) for i in range(12)) if d.weekday() < 5]
    rows = []
    for i in range(SEEDED_COUNT):
        number = f"WR-{FIRST_SEEDED_NUMBER + i}"
        assert number not in LIVE_TICKETS, number
        tare = rng.randrange(26_000, 29_400, 20)
        net_lb = rng.randrange(36_000, 47_000, 20)  # even pounds, so tons are exact to 3 places
        material = "#53 Stone" if rng.random() < 0.6 else "#8 Stone"
        rows.append(dict(
            ticket_number=number, delivery_date=workdays[i * len(workdays) // SEEDED_COUNT],
            truck=f"WR-T{rng.choice([3, 7, 11, 14, 18, 22]):02d}", quarry=rng.choice(QUARRIES),
            job_location=SITES[i % len(SITES)], material=material,
            gross_lb=tare + net_lb, tare_lb=tare, net_tons=Decimal(net_lb) / Decimal(2000),
            unit_price=MATERIALS[material],
        ))
    for row in rows:
        assert row["gross_lb"] - row["tare_lb"] == row["net_tons"] * 2000
        row["cost"] = (row["net_tons"] * row["unit_price"]).quantize(Decimal("0.01"))
    return rows


def sample_image(row: dict):
    """A printed sample-ticket card. Watermarked so nobody mistakes it for a scan."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (850, 1100), "white")
    d = ImageDraw.Draw(img)
    big, mid, small = (ImageFont.load_default(size=s) for s in (40, 30, 24))
    d.rectangle([10, 10, 840, 1090], outline="black", width=4)
    d.rectangle([10, 10, 840, 90], fill=(170, 30, 30))
    d.text((30, 30), "SAMPLE - SEEDED RECORD, NOT A SCAN", fill="white", font=mid)
    d.text((30, 110), SUPPLIER.upper(), fill="black", font=big)
    d.text((30, 160), f"{row['quarry']}  |  Scale ticket", fill=(60, 60, 60), font=small)
    fields = [
        ("Ticket No.", row["ticket_number"]), ("Date", row["delivery_date"].isoformat()),
        ("Truck", row["truck"]), ("Customer", "IBM (sample)"), ("Job / Deliver to", row["job_location"]),
        ("Material", row["material"]), ("Gross (lb)", f"{row['gross_lb']:,}"), ("Tare (lb)", f"{row['tare_lb']:,}"),
        ("Net (lb)", f"{row['gross_lb'] - row['tare_lb']:,}"), ("Net Tons", f"{row['net_tons']:.3f}"),
    ]
    for i, (label, value) in enumerate(fields):
        y = 230 + i * 78
        d.text((40, y), label, fill="black", font=small)
        d.text((330, y), str(value), fill=(20, 20, 140), font=mid)
        d.line([330, y + 42, 810, y + 42], fill="gray", width=2)
    d.text((40, 1040), "Fictional demo data - Wabash Ridge Construction", fill=(120, 120, 120), font=small)
    return img


def _refuse_if_open() -> None:
    """Deleting a database a running server holds would leave it on a ghost file."""
    if not DB_PATH.exists() or shutil.which("lsof") is None:
        return
    holders = subprocess.run(["lsof", "-t", str(DB_PATH)], capture_output=True, text=True).stdout.split()
    if holders:
        raise SystemExit(f"Refusing: the demo database is open (process {', '.join(holders)}). "
                         "Stop the demo API and worker, then reset again.")


def reset() -> int:
    _refuse_if_open()
    assert DEMO_DIR.parent == BACKEND and DEMO_DIR.name == "demo_workspace"
    for path in (DB_PATH, DB_PATH.with_name(DB_PATH.name + "-wal"), DB_PATH.with_name(DB_PATH.name + "-shm"), SCALE_CSV):
        path.unlink(missing_ok=True)
    shutil.rmtree(FILES_DIR, ignore_errors=True)
    FILES_DIR.mkdir(parents=True)

    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, check=True,
                   env={**os.environ, "DATABASE_URL": DATABASE_URL, "STORAGE_DIR": str(FILES_DIR)},
                   stdout=subprocess.DEVNULL)
    seed()
    print(f"Demo reset. Database: {DB_PATH}")
    print(f"Sign in as {PRESENTER[0]} / {PRESENTER[2]}")
    print(f"Seeded scale details (truck, quarry, gross, tare): {SCALE_CSV}")
    return check()


def seed() -> None:
    from app.auth import password_hash
    from app.db import SessionLocal
    from app.models import (AuditEvent, Batch, Material, Project, ScanSlot, Supplier, SupplierRate, Ticket,
                            UploadedFile, User)
    from app.services import storage
    from app.services.workspaces import create_workspace

    store = storage.current()
    rows = seeded_rows()
    with SessionLocal() as db:
        organization, presenter = create_workspace(
            db, company_name=COMPANY, owner_username=PRESENTER[0], owner_display_name=PRESENTER[1],
            encoded_password=password_hash(PRESENTER[2]))
        # Cannot sign in: exists only so seeded approvals are never attributed to a real person.
        approver = User(organization_id=organization.id, username=SEEDED_APPROVER[0], display_name=SEEDED_APPROVER[1],
                        password_hash=password_hash(secrets.token_urlsafe(32)), role="viewer", active=False)
        supplier = Supplier(organization_id=organization.id, name=SUPPLIER, contact="Fictional sample supplier")
        materials = {name: Material(organization_id=organization.id, name=name, unit="ton") for name in MATERIALS}
        project = Project(organization_id=organization.id, code=PROJECT_CODE, name=PROJECT_NAME,
                          job_location="Multiple sites", description=PROJECT_NOTE)
        db.add_all([approver, supplier, project, *materials.values()])
        db.flush()
        db.add_all(SupplierRate(organization_id=organization.id, supplier_id=supplier.id, material_id=m.id,
                                unit_price=MATERIALS[name]) for name, m in materials.items())

        by_day: dict[date, list[dict]] = {}
        for row in rows:
            by_day.setdefault(row["delivery_date"], []).append(row)
        for day, day_rows in sorted(by_day.items()):
            approved_at = datetime.combine(day, time(21, 30), tzinfo=timezone.utc)
            batch = Batch(organization_id=organization.id, project_id=project.id, layout="single", intake_mode="manual",
                          status="ready_for_review", created_by_user_id=approver.id, created_at=approved_at,
                          expected_ticket_count=len(day_rows))
            db.add(batch)
            db.flush()
            images, pngs = [], []
            for row in day_rows:
                image = sample_image(row)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                images.append(image)
                pngs.append(buffer.getvalue())
            pdf = io.BytesIO()
            images[0].save(pdf, format="PDF", save_all=True, append_images=images[1:], resolution=100)
            file = UploadedFile(batch_id=batch.id, original_name=f"{SEEDED_FILE_PREFIX}-{day.isoformat()}.pdf",
                                storage_path=store.save(f"uploads/{batch.id}/seeded.pdf", pdf.getvalue()),
                                sha256=hashlib.sha256(pdf.getvalue()).hexdigest(), status="ready_for_review")
            db.add(file)
            db.flush()
            for page, (row, png) in enumerate(zip(day_rows, pngs), start=1):
                crop = store.save(f"crops/{batch.id}/{page}-0.png", png)
                digest = hashlib.sha256(png).hexdigest()
                db.add(ScanSlot(batch_id=batch.id, file_id=file.id, page=page, position=0, crop_box=[0, 0, 850, 1100],
                                crop_path=crop, crop_sha256=digest, ink_fraction=0.1, detection="content"))
                ticket = Ticket(
                    batch_id=batch.id, organization_id=organization.id, file_id=file.id, source_page=page, position=0,
                    crop_box=[0, 0, 850, 1100], crop_path=crop, crop_sha256=digest,
                    ticket_number=row["ticket_number"], delivery_date=day, material_type=row["material"],
                    tonnage=row["net_tons"], supplier=SUPPLIER, job_location=row["job_location"], flags=[],
                    status="verified", tonnage_confirmed=True, price_snapshot_state="priced",
                    applied_unit_price=row["unit_price"], applied_price_source="rate", approved_cost=row["cost"],
                    verified_by_user_id=approver.id, verified_at=approved_at, created_at=approved_at,
                    raw_extraction=None,  # entered as sample data, never read by a model
                )
                db.add(ticket)
                db.flush()
                db.add_all([
                    AuditEvent(ticket_id=ticket.id, actor_user_id=approver.id, field="status",
                               old_value="needs_review", new_value="verified", created_at=approved_at),
                    AuditEvent(ticket_id=ticket.id, actor_user_id=approver.id, field="verified_unit_price",
                               old_value=None, new_value=str(row["unit_price"]), created_at=approved_at),
                ])
        db.commit()

    with SCALE_CSV.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ticket_number", "delivery_date", "truck", "quarry", "customer", "job_location", "material",
                         "gross_lb", "tare_lb", "net_lb", "net_tons", "unit_price", "cost", "note"])
        for r in rows:
            writer.writerow([r["ticket_number"], r["delivery_date"], r["truck"], r["quarry"], "IBM (sample)",
                             r["job_location"], r["material"], r["gross_lb"], r["tare_lb"], r["gross_lb"] - r["tare_lb"],
                             f"{r['net_tons']:.3f}", r["unit_price"], r["cost"], "SAMPLE - fictional seeded record"])


def check() -> int:
    if not DB_PATH.exists():
        print("No demo database yet. Run: python scripts/ibm_demo.py reset", file=sys.stderr)
        return 1
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import Batch, Project, Ticket, User

    with SessionLocal() as db:
        approver = db.scalar(select(User.id).where(User.username == SEEDED_APPROVER[0]))
        project = db.scalar(select(Project).where(Project.code == PROJECT_CODE))
        in_project = select(Batch.id).where(Batch.project_id == project.id)
        seeded = Ticket.verified_by_user_id == approver
        count, tons, cost = db.execute(select(func.count(), func.sum(Ticket.tonnage), func.sum(Ticket.approved_cost))
                                       .where(Ticket.batch_id.in_(in_project), seeded)).one()
        print(f"\n{project.name} [{project.code}]")
        print(f"  Seeded history: {count} approved records, {tons:.3f} t, ${cost:,.2f}")
        for material, n, t, c in db.execute(
                select(Ticket.material_type, func.count(), func.sum(Ticket.tonnage), func.sum(Ticket.approved_cost))
                .where(Ticket.batch_id.in_(in_project), seeded).group_by(Ticket.material_type)):
            print(f"    {material}: {n} loads, {t:.3f} t, ${c:,.2f}")
        live = db.execute(select(Ticket.ticket_number, Ticket.status, Ticket.tonnage, Ticket.error)
                          .where(Ticket.batch_id.in_(in_project), (Ticket.verified_by_user_id.is_(None)) | ~seeded)
                          .order_by(Ticket.id)).all()
        print(f"  Live uploads: {len(live) or 'none yet'}")
        for number, status, t, error in live:
            print(f"    {number or '(no number read)'}: {status}" + (f", {t} t" if t is not None else "")
                  + (f" - {error}" if error else ""))
        clash = db.scalar(select(func.count()).where(seeded, Ticket.number_key.in_(LIVE_TICKETS)))
        if clash:
            print("  ERROR: a live demo ticket number is in the seeded history.", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["reset", "check", "env"])
    command = parser.parse_args().command
    # Point the app at the demo workspace before anything from app/ is imported.
    if "app.config" in sys.modules:
        raise SystemExit("Refusing: app settings were loaded before the demo database was selected.")
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = str(FILES_DIR)
    if command == "env":
        print(f"export DATABASE_URL={DATABASE_URL} STORAGE_DIR={FILES_DIR}")
        return 0
    return reset() if command == "reset" else check()


if __name__ == "__main__":
    raise SystemExit(main())
