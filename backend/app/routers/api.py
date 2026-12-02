import hashlib
import json
import uuid
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import current_organization_id
from ..config import settings
from ..db import SessionLocal, get_db
from ..models import AuditEvent, Batch, Hauler, InvoiceTicketLink, Project, ScanEvent, ScanSlot, Ticket, UploadedFile, User, as_utc
from ..permissions import has_permission, require
from ..rate_limit import limited
from ..schemas import BatchOut, BatchProgress, BatchQueueRow, FlagIn, TicketOut, TicketPatch, VerifyIn
from ..services import haul_billing as haul_svc
from ..services import units
from ..services import export as export_svc
from ..services import duplicates as dup_svc
from ..services import consistency, pipeline, jobqueue, scan_manifest, splitter, storage
from ..services.locks import take_turn
from ..services import pricing as pricing_svc
from ..services.accounts import names_by_id
from ..services.pricing import norm
from ..services.extraction import ExtractionError, get_extractor
from ..services.validation import compute_flags

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)

ALLOWED_EXT = {".pdf", ".jpg", ".jpeg", ".png"}
MAGIC = {b"%PDF": ".pdf", b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}
EDITABLE = ["ticket_number", "delivery_date", "material_type", "tonnage", "supplier", "job_location"]


def _sniff_ok(data: bytes, ext: str) -> bool:
    """Check real content, not just the filename."""
    for magic, kind in MAGIC.items():
        if data.startswith(magic):
            return kind == ext or (kind == ".jpg" and ext == ".jpeg")
    return False


def _notify_worker(_background: BackgroundTasks, _job_id: int) -> None:
    """The dedicated CLI worker polls the persisted queue independently.

    Deliberately NO FastAPI BackgroundTasks extraction here: the web request
    must not execute expensive AI work or depend on the server staying alive.
    """


def _drain_job_for_tests() -> None:
    """Test-only adapter used by the integration fixture.

    Synthetic tests retain synchronous TestClient behavior without enabling
    in-process extraction in any production request handler.
    """
    with SessionLocal() as db:
        claimed = jobqueue.claim_next(db)
        if claimed is None:
            return
        job_id, token = claimed
        jobqueue.execute_claimed(db, job_id, token, extractor_factory=get_extractor)


def _pdf_problem(data: bytes) -> str | None:
    try:
        splitter.check_pdf(data, dpi=settings.render_dpi, max_pages=settings.max_pdf_pages,
                           max_page_pixels=settings.max_rendered_page_pixels,
                           max_total_pixels=settings.max_total_pdf_pixels)
    except splitter.PdfError as exc:
        return str(exc)
    return None


def _already_uploaded(db: Session, organization_id: int, validated: list) -> list[str]:
    """Files in this upload whose exact bytes are already in one of this company's batches,
    and weren't a failure there. Named with the batch, so the person can open it."""
    checksums = {checksum: name for _, name, _, checksum in validated}
    rows = db.execute(
        select(UploadedFile.sha256, UploadedFile.batch_id, Batch.created_at)
        .join(Batch, Batch.id == UploadedFile.batch_id)
        .where(Batch.organization_id == organization_id, UploadedFile.sha256.in_(list(checksums)),
               UploadedFile.status != "failed")
        .order_by(Batch.id)
    ).all()
    first: dict[str, int] = {}
    for checksum, batch_id, _ in rows:
        first.setdefault(checksum, batch_id)
    return [f"{checksums[c]} is already in batch #{b}" for c, b in first.items()]


@router.post("/batches", response_model=BatchOut, dependencies=[Depends(limited("uploads"))])
def create_batch(
    background: BackgroundTasks,
    layout: str = Form("single"),
    intake_mode: str = Form("extract"),
    project_id: int | None = Form(None),
    expected_ticket_count: int | None = Form(None, ge=0, le=100_000),
    files: list[UploadFile] = File(...),
    user: User = Depends(require("tickets.upload")),
    db: Session = Depends(get_db),
):
    # Not async: reading and storing files here would otherwise stop every other request.
    organization_id = user.organization_id
    if layout not in splitter.LAYOUTS:
        raise HTTPException(422, "layout must be 'auto', 'single' or 'grid_2x2'")
    if intake_mode not in ("extract", "manual"):
        raise HTTPException(422, "intake_mode must be 'extract' or 'manual'")
    if intake_mode == "extract" and not settings.ai_reading_enabled:
        # Before anything is stored: an upload that would be read can't be made here at all.
        raise HTTPException(409, "Automatic reading is turned off for this workspace. Upload for entry by hand instead.")
    if project_id is not None:
        project = db.scalar(select(Project).where(
            Project.id == project_id, Project.organization_id == organization_id
        ))
        if not project:
            raise HTTPException(404, "Project not found")
        if project.status != "active":
            raise HTTPException(409, "Project is archived; unarchive it to upload more tickets")
    if len(files) > settings.max_batch_files:
        raise HTTPException(
            413,
            f"Too many files in one batch (limit: {settings.max_batch_files}). "
            "Split the upload into smaller batches.",
        )
    # Validate the entire selection BEFORE creating a batch or storing any
    # files. Silently dropping an invalid file is dangerous: a contractor could
    # believe every delivery ticket in the scan was recorded.
    validated: list[tuple[UploadFile, str, str, str]] = []
    rejected: list[str] = []
    total_bytes = 0
    for up in files:
        original_name = Path(up.filename or "").name or "(unnamed file)"
        ext = Path(original_name).suffix.lower()
        data = up.file.read(settings.max_upload_bytes + 1)
        total_bytes += len(data)
        if len(original_name) > 255:
            rejected.append("A file name exceeds 255 characters; rename the scan before uploading")
        elif ext in (".heic", ".heif"):
            rejected.append(f"{original_name}: iPhone HEIC photos can't be read yet. Export it as JPEG (on a Mac: open it "
                            "in Preview, File > Export, JPEG), or set the iPhone's Camera > Formats to Most Compatible")
        elif ext not in ALLOWED_EXT:
            rejected.append(f"{original_name}: unsupported file type (PDF, JPG, PNG only)")
        elif not data:
            rejected.append(f"{original_name}: file is empty")
        elif len(data) > settings.max_upload_bytes:
            rejected.append(f"{original_name}: exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB file limit")
        elif not _sniff_ok(data, ext):
            rejected.append(f"{original_name}: content does not match its file extension")
        elif ext == ".pdf" and (problem := _pdf_problem(data)):
            # Caught here, not minutes later in the worker: the same limits and the same words.
            rejected.append(f"{original_name}: {problem}")
        else:
            validated.append((up, original_name, ext, pipeline.sha256_bytes(data)))
        up.file.seek(0)

    if total_bytes > settings.max_batch_total_bytes:
        raise HTTPException(
            413,
            f"Batch exceeds {settings.max_batch_total_bytes // (1024 * 1024)} MB total. "
            "Split the upload into smaller batches; no files were processed.",
        )
    if rejected:
        raise HTTPException(400, "Upload rejected; no files were processed. Remove or replace: " + "; ".join(rejected))
    if not validated:
        raise HTTPException(400, "No valid files were provided")
    seen: dict[str, str] = {}
    twice = [f"{name} and {seen[checksum]} are the same file" for _, name, _, checksum in validated
             if checksum in seen or seen.setdefault(checksum, name) is None]
    if twice:
        raise HTTPException(400, "Upload rejected; no files were processed. " + "; ".join(twice))
    repeats = _already_uploaded(db, organization_id, validated)
    if repeats:
        # The same bytes would be read again (an AI read per ticket) and every ticket would
        # come back as a duplicate to dismiss. A file whose earlier upload failed can be sent again.
        raise HTTPException(409, "Already uploaded; no files were processed. " + "; ".join(repeats))

    batch = Batch(layout=layout, intake_mode=intake_mode, status="uploaded",
                  project_id=project_id, organization_id=organization_id,
                  created_by_user_id=user.id, expected_ticket_count=expected_ticket_count)
    store = storage.current()
    upload_folder = None
    try:
        db.add(batch)
        db.flush()
        upload_folder = f"uploads/{batch.id}"
        for up, original_name, ext, checksum in validated:
            # Stored privately, under a random name, and never over another file.
            key = store.save(f"{upload_folder}/{uuid.uuid4().hex}{ext}", up.file.read())
            db.add(UploadedFile(
                batch_id=batch.id, original_name=original_name,
                storage_path=key, sha256=checksum,
            ))
        job = jobqueue.enqueue(db, batch.id)
        db.commit()
    except Exception:
        db.rollback()
        if upload_folder is not None:
            store.delete_prefix(upload_folder)
        raise

    _notify_worker(background, job.id)
    db.refresh(batch)
    return batch


class RegionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # [left, top, right, bottom] in page pixels, the same as every ticket's crop_box.
    crop_box: list[float] = Field(min_length=4, max_length=4)


MIN_REGION_PIXELS = 20


def _overlap(a, b) -> float:
    """Intersection over union of two boxes."""
    inter = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


@router.post("/files/{file_id}/pages/{page_no}/regions", response_model=TicketOut, status_code=201,
             dependencies=[Depends(limited("uploads"))])
def add_region(file_id: int, page_no: int, body: RegionIn, db: Session = Depends(get_db),
               user: User = Depends(require("tickets.upload"))):
    """Recover a ticket the layout missed: a person draws a box on the page and gets a
    new, unapproved ticket record (needs_review, blank fields, no AI call) cut from it.

    The box is a new slot on the page, marked as a real ticket by this person, so the
    scan check counts it. Nothing else on the page changes. A wrong region is removed the
    usual way: skip its ticket (a manager action), which keeps its history.
    """
    organization_id = user.organization_id
    file = db.scalar(select(UploadedFile).join(Batch, Batch.id == UploadedFile.batch_id).where(
        UploadedFile.id == file_id, Batch.organization_id == organization_id))
    if file is None:
        raise HTTPException(404, "File not found")
    batch = file.batch
    if batch.status in ("uploaded", "processing"):
        raise HTTPException(409, "This batch is still processing. Wait until it finishes.")
    try:
        pages = pipeline.pages_for(file, storage.current().read(file.storage_path))
    except (splitter.PdfError, OSError):
        raise HTTPException(409, "The stored scan could not be read. Nothing was changed.") from None
    if not 1 <= page_no <= len(pages):
        raise HTTPException(404, "That page is not available.")
    page = pages[page_no - 1]
    box = splitter.clamp_box(body.crop_box, page.width, page.height)
    if box is None or box[2] - box[0] < MIN_REGION_PIXELS or box[3] - box[1] < MIN_REGION_PIXELS:
        raise HTTPException(422, f"Draw a box at least {MIN_REGION_PIXELS} pixels wide and high, inside the page.")
    slots = scan_manifest.slots_by_position(db, file.id)
    for (slot_page, position), slot in slots.items():
        if slot_page == page_no and _overlap(slot.crop_box, box) >= 0.9:
            raise HTTPException(409, f"This area is already on record: page {page_no}, slot {position + 1}.")
    taken = {position for slot_page, position in slots if slot_page == page_no}
    taken |= set(db.scalars(select(Ticket.position).where(Ticket.file_id == file.id, Ticket.source_page == page_no)))
    position = max(taken, default=-1) + 1
    crop = splitter.Crop(position, box, page.crop(box))
    try:
        # The slot's crop path (scan_manifest.record_slot). Replaced, so a crop left by an
        # earlier attempt that did not commit can never stand in for this box.
        storage.current().save_png(storage.reference_for(
            f"crops/{file.batch_id}/f{file.id}_p{page_no}_c{position}.png"), crop.image, replace=True)
        slot = scan_manifest.record_slot(db, file, slots, page_no, crop, pipeline.sha256_bytes)
        slot.decision, slot.decided_by_user_id, slot.decided_at = "real_ticket", user.id, scan_manifest.utcnow()
        db.flush()
        ticket = Ticket(batch_id=file.batch_id, file_id=file.id, source_page=page_no, position=position,
                        crop_box=list(box), crop_path=storage.reference_for(slot.crop_path),
                        crop_sha256=slot.crop_sha256)
        pipeline.set_blank_fields(ticket)
        db.add(ticket)
        db.flush()
        region = ",".join(str(v) for v in box)
        db.add(AuditEvent(ticket_id=ticket.id, actor_user_id=user.id, field="created_from_region",
                          old_value=None, new_value=f"page {page_no}, box {region}"))
        scan_manifest.record_event(db, batch.id, user.id, "added_region", slot_id=slot.id, new=f"p{page_no} {region}")
        db.flush()
        scan_manifest.settle_statuses(db, batch)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Someone else added a region on this page at the same moment. "
                                 "Reload the page and try again.") from None
    db.refresh(ticket)
    return _out(db, ticket, organization_id)


@router.get("/batches", response_model=list[BatchOut])
def list_batches(db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    return db.scalars(select(Batch).where(
        Batch.organization_id == organization_id
    ).order_by(Batch.id.desc())).all()


OPEN_TICKET_STATES = ("needs_review", "flagged", "failed")


@router.get("/batches/queue", response_model=list[BatchQueueRow])
def batch_queue(open_only: bool = True, project_id: int | None = None, limit: int = Query(100, ge=1, le=500),
                db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    """Uploads people can come back to, newest first. A fixed number of queries."""
    query = select(Batch).where(Batch.organization_id == organization_id)
    if project_id is not None:
        query = query.where(Batch.project_id == project_id)
    if open_only:
        unfinished = select(Ticket.id).where(Ticket.batch_id == Batch.id, Ticket.status.in_(OPEN_TICKET_STATES)).exists()
        faint = select(ScanSlot.id).where(ScanSlot.batch_id == Batch.id, ScanSlot.detection == "faint",
                                          ScanSlot.decision.is_(None)).exists()
        query = query.where(Batch.status.in_(("uploaded", "processing", "failed")) | unfinished | faint)
    batches = list(db.scalars(query.order_by(Batch.id.desc()).limit(limit)))
    ids = [b.id for b in batches]
    if not ids:
        return []
    counts: dict[int, dict[str, int]] = {}
    for batch_id, status, count in db.execute(
        select(Ticket.batch_id, Ticket.status, func.count()).where(Ticket.batch_id.in_(ids))
        .group_by(Ticket.batch_id, Ticket.status)
    ):
        counts.setdefault(batch_id, {})[status] = count
    files: dict[int, list[int]] = {}
    for batch_id, status, count in db.execute(
        select(UploadedFile.batch_id, UploadedFile.status, func.count()).where(UploadedFile.batch_id.in_(ids))
        .group_by(UploadedFile.batch_id, UploadedFile.status)
    ):
        row = files.setdefault(batch_id, [0, 0])
        row[0] += count
        row[1] += count if status == "failed" else 0
    # A faint slot that already became a ticket needs no decision.
    open_slots = set(db.execute(select(ScanSlot.batch_id, ScanSlot.file_id, ScanSlot.page, ScanSlot.position).where(
        ScanSlot.batch_id.in_(ids), ScanSlot.detection == "faint", ScanSlot.decision.is_(None))).all())
    if open_slots:
        ticketed = set(db.execute(select(Ticket.batch_id, Ticket.file_id, Ticket.source_page, Ticket.position).where(
            Ticket.batch_id.in_({slot[0] for slot in open_slots}))).all())
        open_slots -= ticketed
    faint_counts: dict[int, int] = {}
    for slot in open_slots:
        faint_counts[slot[0]] = faint_counts.get(slot[0], 0) + 1
    projects = {p.id: p for p in db.scalars(select(Project).where(
        Project.id.in_({b.project_id for b in batches if b.project_id}), Project.organization_id == organization_id))}
    people = names_by_id(db, organization_id)
    rows = []
    for batch in batches:
        count = counts.get(batch.id, {})
        file_count = files.get(batch.id, [0, 0])
        project = projects.get(batch.project_id)
        rows.append(BatchQueueRow(
            id=batch.id, project_id=batch.project_id, project_code=project.code if project else None,
            project_name=project.name if project else None, status=batch.status, intake_mode=batch.intake_mode,
            created_at=batch.created_at, created_by=people.get(batch.created_by_user_id),
            files=file_count[0], failed_files=file_count[1], expected_ticket_count=batch.expected_ticket_count,
            tickets=sum(count.values()), needs_review=count.get("needs_review", 0), flagged=count.get("flagged", 0),
            verified=count.get("verified", 0), skipped=count.get("skipped", 0), failed=count.get("failed", 0),
            faint_slots=faint_counts.get(batch.id, 0),
        ))
    return rows


@router.get("/batches/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: int, db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    batch = db.scalar(select(Batch).where(
        Batch.id == batch_id, Batch.organization_id == organization_id
    ))
    if not batch:
        raise HTTPException(404, "Batch not found")
    out = BatchOut.model_validate(batch)
    if batch.status in ("uploaded", "processing"):
        out.progress = batch_progress(db, batch)
    return out


def batch_progress(db: Session, batch: Batch) -> BatchProgress:
    """Counted from what's on record, the same way the worker decides what to read."""
    file_ids = select(UploadedFile.id).where(UploadedFile.batch_id == batch.id)
    expected = db.scalar(select(func.count()).select_from(ScanSlot).where(
        ScanSlot.file_id.in_(file_ids),
        or_(ScanSlot.detection == "content", ScanSlot.decision == "real_ticket"))) or 0
    counts = dict(db.execute(select(Ticket.status, func.count()).where(Ticket.batch_id == batch.id).group_by(Ticket.status)).all())
    again = db.scalar(select(func.count()).select_from(Ticket).where(
        Ticket.batch_id == batch.id, Ticket.status == "failed", Ticket.error == pipeline.READING_AGAIN)) or 0
    failed = counts.get("failed", 0)
    return BatchProgress(
        expected=expected, read=sum(counts.values()) - failed, failed=failed - again, reading_again=again,
        files_waiting=sum(1 for f in batch.files if f.status == "uploaded"),
    )


class BatchProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: int = Field(gt=0)


@router.patch("/batches/{batch_id}/project", response_model=BatchOut)
def move_batch(batch_id: int, body: BatchProjectIn, db: Session = Depends(get_db),
               user: User = Depends(require("projects.manage"))):
    """Fix an upload filed under the wrong project. Invoice comparisons recompute
    from current tickets, so they follow automatically; a ticket a person already
    linked to an invoice line has to be released first."""
    organization_id = user.organization_id
    batch = db.scalar(select(Batch).where(Batch.id == batch_id, Batch.organization_id == organization_id))
    if batch is None:
        raise HTTPException(404, "Batch not found")
    target = db.scalar(select(Project).where(Project.id == body.project_id, Project.organization_id == organization_id))
    if target is None:
        raise HTTPException(404, "Project not found")
    if target.status != "active":
        raise HTTPException(409, "Project is archived; unarchive it to move tickets into it")
    if batch.project_id == target.id:
        return batch
    linked = db.scalar(select(func.count()).select_from(InvoiceTicketLink).join(Ticket, Ticket.id == InvoiceTicketLink.ticket_id).where(
        Ticket.batch_id == batch_id, InvoiceTicketLink.released_at.is_(None)))
    if linked:
        raise HTTPException(409, f"{linked} ticket(s) in this batch are linked to an invoice line. Release those links first.")
    old_code = db.scalar(select(Project.code).where(Project.id == batch.project_id)) if batch.project_id else None
    db.add(ScanEvent(batch_id=batch_id, actor_user_id=user.id, action="project_changed",
                     old_value=old_code, new_value=target.code))
    batch.project_id = target.id
    db.commit()
    db.refresh(batch)
    return batch


@router.post("/batches/{batch_id}/retry", response_model=BatchOut, dependencies=[Depends(limited("uploads"))])
def retry_batch(batch_id: int, background: BackgroundTasks, db: Session = Depends(get_db),
                user: User = Depends(require("tickets.upload"))):
    organization_id = user.organization_id
    batch = db.scalar(select(Batch).where(
        Batch.id == batch_id, Batch.organization_id == organization_id
    ))
    if not batch:
        raise HTTPException(404, "Batch not found")
    if batch.status != "failed":
        raise HTTPException(409, "Only failed batches can be retried; wait until processing finishes")
    if not any(f.status in ("failed", "uploaded", "processing") for f in batch.files):
        raise HTTPException(409, "No failed or interrupted files to retry")
    # Atomically reserve this retry before enqueuing. Two simultaneous retry
    # requests must not create duplicate worker attempts for the same batch.
    claimed = db.execute(
        update(Batch).where(
            Batch.id == batch_id, Batch.organization_id == organization_id,
            Batch.status == "failed",
        ).values(status="processing")
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "A retry is already in progress")
    job = jobqueue.enqueue(db, batch_id, only_failed=True)
    db.commit()
    _notify_worker(background, job.id)
    db.refresh(batch)
    return batch


@router.get("/batches/{batch_id}/tickets", response_model=list[TicketOut])
def list_tickets(batch_id: int, db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    batch = db.scalar(select(Batch.id).where(
        Batch.id == batch_id, Batch.organization_id == organization_id
    ))
    if batch is None:
        raise HTTPException(404, "Batch not found")
    q = select(Ticket).where(Ticket.batch_id == batch_id).order_by(Ticket.file_id, Ticket.source_page, Ticket.position)
    tickets = db.scalars(q).all()
    table = pricing_svc.rate_table(db, organization_id)
    index = dup_svc.load_index(db, organization_id, tickets)
    # One read of the catalog serves both the exact rate lookup and the "did you mean" check.
    similar = consistency.similar_names(db, organization_id)
    names = similar.normalized()
    people = names_by_id(db, organization_id)
    aliases = pricing_svc.alias_suggestions(db, organization_id, names)
    numbers = consistency.ticket_numbers(db, organization_id)
    return [
        _out(db, ticket, organization_id, table, duplicate_index=index, catalog=names, people=people, aliases=aliases,
             similar=similar, numbers=numbers)
        for ticket in tickets
    ]


def _out(
    db: Session, t: Ticket, organization_id: int, table=None, *,
    duplicate_index: dup_svc.DuplicateIndex | None = None,
    catalog: tuple[set[str], set[str]] | None = None,
    people: dict[int, str] | None = None,
    aliases: dict[tuple[str, str], str] | None = None,
    similar: consistency.SimilarNames | None = None,
    numbers: consistency.TicketNumbers | None = None,
) -> TicketOut:
    """Ticket plus pricing and duplicates, reusing per-list data when supplied."""
    table = table if table is not None else pricing_svc.rate_table(db, organization_id)
    price, source = pricing_svc.effective_price_for(t, table)
    if t.status == "verified" and t.price_snapshot_state is None:
        notes = ["Legacy verified ticket: its historical rate is unknown. Enter the documented rate as an override, then re-verify to lock its cost."]
    elif t.status == "verified" and t.price_snapshot_state == "unpriced":
        notes = ["No rate was available at verification. Enter the documented rate as an override and re-verify this ticket."]
    elif price is None:
        notes = (pricing_svc.unresolved_names(db, t, organization_id, catalog)
                 or [pricing_svc.unpriced_reason(t, table) or "No rate configured for this supplier and material"])
    else:
        notes = []
    out = TicketOut.model_validate(t)
    return out.model_copy(update=dict(
        unit_price=price, price_source=source, cost=pricing_svc.cost_for(t, price),
        duplicates=(duplicate_index.find(t) if duplicate_index is not None
                    else dup_svc.find_duplicates(db, t, organization_id)),
        pricing_notes=notes,
        verified_by=_verified_by(db, t, organization_id, people),
        suggestions=pricing_svc.suggestions_for(
            t, aliases if aliases is not None else pricing_svc.alias_suggestions(db, organization_id)),
        as_read={field: str(t.raw_extraction[field]) for field in EDITABLE
                 if isinstance(t.raw_extraction, dict) and t.raw_extraction.get(field) not in (None, "")},
        similar=(similar or consistency.similar_names(db, organization_id)).for_ticket(t),
        number_warning=(numbers or consistency.ticket_numbers(db, organization_id)).warning(t),
        revision=ticket_revision(t, price),
    ))


def ticket_revision(t: Ticket, price: Decimal | None) -> str:
    """A short fingerprint of what a reviewer relies on, including the price that
    approving would lock. Decimals are formatted at stored precision, so a value
    and its reload always agree."""
    parts = [
        t.ticket_number, t.delivery_date.isoformat() if t.delivery_date else None, t.material_type,
        f"{t.tonnage:.3f}" if t.tonnage is not None else None, t.supplier, t.job_location,
        f"{t.unit_price_override:.4f}" if t.unit_price_override is not None else None,
        f"{price:.4f}" if price is not None else None,
        t.status, bool(t.tonnage_confirmed),
        *([t.hauler_id, t.truck_number] if t.hauler_id is not None or t.truck_number else []),
        # Only when not the default, so a ticket in tons keeps the revision it always had.
        *([t.unit] if (t.unit or "ton") != "ton" else []),
        *([str(t.gross_weight), str(t.tare_weight), t.weight_unit] if t.gross_weight is not None or t.tare_weight is not None else []),
    ]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def _require_revision(db: Session, t: Ticket, organization_id: int, if_match: str | None) -> None:
    """Refuse to act on a ticket that changed since the person last saw it.

    Without this, a manager with a stale page could approve 22 tons while looking
    at 20, or lock a rate they never saw. Optional, so scripts that read first
    still work; the browser always sends it.
    """
    if if_match is None:
        return
    price, _ = pricing_svc.effective_price_for(t, pricing_svc.rate_table(db, organization_id))
    if if_match.strip().strip('"') != ticket_revision(t, price):
        raise HTTPException(409, {
            "code": "ticket_changed",
            "message": "Someone else changed this ticket or its rate while you had it open. Nothing was saved. "
                       "The latest values are shown now: check them against the scan.",
        })


def _verified_by(db: Session, t: Ticket, organization_id: int,
                 people: dict[int, str] | None) -> str | None:
    if t.status != "verified" or t.verified_by_user_id is None:
        return None
    if people is None:
        people = names_by_id(db, organization_id)
    return people.get(t.verified_by_user_id)


def _clear_haul(t: Ticket) -> None:
    """The locked hauling charge goes with the approval; it's worked out again at the next one."""
    t.haul_billing = t.haul_rate_id = t.haul_unit_rate = t.haul_cost = None


def _withdraw_approval(t: Ticket) -> None:
    """Clear the current approver; the audit trail keeps who approved before."""
    t.verified_by_user_id = None
    t.verified_at = None


def _audit(db: Session, t: Ticket, user: User, field: str, old, new) -> None:
    db.add(AuditEvent(
        ticket_id=t.id, actor_user_id=user.id, field=field,
        old_value=None if old is None else str(old),
        new_value=None if new is None else str(new),
    ))


def _ticket_or_404(db: Session, ticket_id: int, organization_id: int, *, lock: bool = False) -> Ticket:
    query = select(Ticket).join(Batch, Batch.id == Ticket.batch_id).where(
        Ticket.id == ticket_id, Batch.organization_id == organization_id
    )
    if lock:  # Held until commit on PostgreSQL. SQLite serializes writers already.
        query = query.with_for_update(of=Ticket)
    t = db.scalar(query)
    if not t:
        raise HTTPException(404, "Ticket not found")
    return t


def apply_review_edit(db: Session, t: Ticket, user: User, field: str, new) -> bool:
    """One audited change to an unapproved ticket. False when nothing changed.
    A previewed price no longer applies; it is captured at approval as usual."""
    old = getattr(t, field)
    if old == new:
        return False
    _audit(db, t, user, field, old, new)
    setattr(t, field, new)
    t.price_snapshot_state = "pending"
    t.applied_unit_price = None
    t.applied_price_source = None
    _refresh_flags(t)
    return True


def _refresh_flags(t: Ticket) -> None:
    t.flags = compute_flags(
        ticket_number=t.ticket_number, delivery_date=t.delivery_date, material_type=t.material_type,
        tonnage=t.tonnage, supplier=t.supplier, job_location=t.job_location, raw_date="x" if t.delivery_date else None,
        unit=t.unit, gross_weight=t.gross_weight, tare_weight=t.tare_weight, weight_unit=t.weight_unit)


def _convert_pounds(t: Ticket, changes: dict) -> None:
    """A quantity entered in pounds is saved in tons (2,000 lb = 1 t), keeping the pounds.

    The figure as written goes to source_quantity/source_unit, so the record always shows
    where its tons came from. Entering the quantity in any other unit clears that source.
    """
    if changes.get("unit") == "lb":
        pounds = changes.get("tonnage", t.tonnage if t.source_unit != "lb" else t.source_quantity)
        if pounds is None:
            raise HTTPException(422, "Enter the pounds to convert them to tons.")
        changes["tonnage"] = units.pounds_to_tons(pounds)
        changes["unit"], changes["source_quantity"], changes["source_unit"] = "ton", pounds, "lb"
        if changes["tonnage"] <= 0:
            raise HTTPException(422, "That's less than a thousandth of a ton. Check the pounds.")
    elif "tonnage" in changes or "unit" in changes:
        changes["source_quantity"] = changes["source_unit"] = None
    if changes.get("unit") is None and "unit" in changes:
        changes.pop("unit")  # unit can't be blank: it is always ton, cy, load, each or gal


@router.patch("/tickets/{ticket_id}", response_model=TicketOut)
def patch_ticket(ticket_id: int, patch: TicketPatch, db: Session = Depends(get_db),
                 user: User = Depends(require("tickets.edit")), if_match: str | None = Header(None)):
    organization_id = user.organization_id
    t = _ticket_or_404(db, ticket_id, organization_id, lock=True)
    _require_revision(db, t, organization_id, if_match)
    changes = patch.model_dump(exclude_unset=True)
    if changes.get("hauler_id") is not None and not db.scalar(select(Hauler.id).where(
            Hauler.id == changes["hauler_id"], Hauler.organization_id == organization_id)):
        raise HTTPException(404, "Hauler not found")
    if (
        "unit_price_override" in changes
        and changes["unit_price_override"] != t.unit_price_override
        and not has_permission(user, "tickets.price_override")
    ):
        # A price override changes locked project cost; it is a manager decision.
        raise HTTPException(403, "Your role does not allow changing a ticket's unit price.")
    _convert_pounds(t, changes)
    changed = False
    for field, new in changes.items():
        if isinstance(new, str):
            new = new.strip() or None
        if field == "tonnage" and new is not None:
            new = new.quantize(Decimal("0.001"))  # same precision as stored values
        if field == "unit_price_override" and new is not None:
            new = new.quantize(Decimal("0.0001"))
        old = getattr(t, field)
        if old == new:
            continue
        changed = True
        _audit(db, t, user, field, old, new)
        setattr(t, field, new)
        if field in ("tonnage", "unit"):  # a changed quantity must be re-confirmed
            t.tonnage_confirmed = False
        if t.status == "verified":
            # Any changed field (including price) invalidates the previous approval.
            t.status = "needs_review"
            t.tonnage_confirmed = False
            _withdraw_approval(t)
    if t.status == "failed" and changed:
        t.status, t.error = "needs_review", None  # manual entry recovers a failed extraction
        db.flush()
        scan_manifest.settle_statuses(db, db.get(Batch, t.batch_id))
    if changed:
        # Any edit invalidates a previously applied historical price; the
        # updated rate must be explicitly captured during re-verification.
        t.price_snapshot_state = "pending"
        t.applied_unit_price = None
        t.applied_price_source = None
        t.approved_cost = None
        _clear_haul(t)
    _refresh_flags(t)
    db.commit()
    return _out(db, t, organization_id)


@router.post("/tickets/{ticket_id}/verify", response_model=TicketOut)
def verify_ticket(ticket_id: int, body: VerifyIn | None = Body(default=None), db: Session = Depends(get_db),
                  user: User = Depends(require("tickets.verify")), if_match: str | None = Header(None)):
    organization_id = user.organization_id
    t = _ticket_or_404(db, ticket_id, organization_id, lock=True)
    _require_revision(db, t, organization_id, if_match)
    # Validate the current values rather than trusting stale extraction flags.
    _refresh_flags(t)
    # Unusually high tonnage is a warning, not an absolute rejection: some
    # legitimate delivery tickets may be for a bulk shipment.
    # So is a scale ticket whose gross minus tare differs from its net: the person checks
    # it against the scan and approves the right figure. Tare above gross does block.
    blocking = [f for f in t.flags if not f.startswith(("Tonnage unusually large", "Weights: gross minus tare"))]
    if blocking:
        raise HTTPException(422, "Resolve ticket issues before verification: " + "; ".join(blocking))
    if t.status != "verified":
        # People approving copies of one delivery take turns, so the second sees
        # the first's result. Other companies' documents never influence this.
        if t.crop_sha256:
            take_turn(db, "approve-scan", organization_id, t.crop_sha256)
            # An EXACT scan already approved in this company would double-count
            # tons and cost. A person can't override this one.
            approved_copy = db.scalar(select(Ticket.id).where(
                Ticket.organization_id == organization_id, Ticket.crop_sha256 == t.crop_sha256,
                Ticket.id != t.id, Ticket.status == "verified").limit(1))
            if approved_copy is not None:
                raise HTTPException(
                    409,
                    "Identical scanned ticket already verified in this company. "
                    "Review the original; flag or skip the duplicate instead of "
                    "counting its quantity and cost twice.",
                )
        # The same supplier ticket number is very likely the same delivery, but a
        # supplier could reuse one. So a person decides, and that's on the record.
        if t.ticket_number and t.supplier:
            take_turn(db, "approve-number", organization_id, norm(t.supplier), t.number_key)
            other = db.scalar(select(Ticket).where(
                Ticket.organization_id == organization_id, Ticket.number_key == t.number_key,
                Ticket.supplier_key == t.supplier_key, Ticket.id != t.id, Ticket.status == "verified").limit(1))
            if other is not None:
                if not (body and body.confirm_duplicate):
                    raise HTTPException(409, {
                        "code": "possible_duplicate",
                        "message": f"{t.supplier} ticket {t.ticket_number} is already approved "
                                   f"(batch {other.batch_id}, page {other.source_page}, ticket {other.position + 1}).",
                    })
                _audit(db, t, user, "duplicate_override", None, f"approved alongside ticket {other.id}")
    if t.status == "verified":
        if t.price_snapshot_state is None:
            raise HTTPException(409, "Historical unit price is unknown. Enter the documented rate as a ticket override and verify again.")
        if t.price_snapshot_state in ("priced", "unpriced"):
            return _out(db, t, organization_id)  # repeated verify must not reprice an approved ticket

    table = pricing_svc.rate_table(db, organization_id)
    price, source = pricing_svc.unit_price_for(t, table)
    _audit(db, t, user, "status", t.status, "verified")
    _audit(db, t, user, "verified_unit_price", None, price)
    # Hauling, once: never on top of a delivered (freight-included) price or an hourly shift.
    freight = table.for_ticket(t).freight if source in ("rate", "project_rate") else None
    haul = haul_svc.charge_for(t, project_id=db.scalar(select(Batch.project_id).where(Batch.id == t.batch_id)),
                               freight=freight, rates=haul_svc.unit_rates(db, organization_id) if t.hauler_id else [])
    t.haul_billing, t.haul_rate_id, t.haul_unit_rate, t.haul_cost = haul.billing, haul.rate_id, haul.unit_rate, haul.cost
    if haul.billing:
        _audit(db, t, user, "haul_charge", None, f"{haul.billing}{f' {haul.cost}' if haul.cost is not None else ''}")
    t.applied_unit_price = price
    t.applied_price_source = source
    t.price_snapshot_state = "priced" if price is not None else "unpriced"
    t.approved_cost = pricing_svc.to_cents(t.tonnage * price) if price is not None and t.tonnage is not None else None
    t.status, t.tonnage_confirmed = "verified", True
    if t.flag_note is not None:  # Settled by this approval; the audit trail keeps it.
        _audit(db, t, user, "flag_note", t.flag_note, None)
        t.flag_note = None
    t.verified_by_user_id = user.id
    t.verified_at = datetime.now(timezone.utc)
    db.commit()
    return _out(db, t, organization_id)


@router.post("/tickets/{ticket_id}/flag", response_model=TicketOut)
def flag_ticket(ticket_id: int, body: FlagIn | None = Body(default=None), db: Session = Depends(get_db),
                user: User = Depends(require("tickets.flag")), if_match: str | None = Header(None)):
    """Defer a questionable ticket without approving its quantity or cost."""
    organization_id = user.organization_id
    t = _ticket_or_404(db, ticket_id, organization_id, lock=True)
    _require_revision(db, t, organization_id, if_match)
    if t.status != "flagged":
        _audit(db, t, user, "status", t.status, "flagged")
    note = (body.note or "").strip() or None if body is not None else None
    if note != t.flag_note and (body is not None):
        _audit(db, t, user, "flag_note", t.flag_note, note)
        t.flag_note = note
    t.status = "flagged"
    _withdraw_approval(t)
    t.tonnage_confirmed = False
    t.price_snapshot_state = "pending"
    t.applied_unit_price = None
    t.applied_price_source = None
    t.approved_cost = None
    _clear_haul(t)
    db.commit()
    return _out(db, t, organization_id)


@router.post("/tickets/{ticket_id}/skip", response_model=TicketOut)
def skip_ticket(ticket_id: int, db: Session = Depends(get_db),
                user: User = Depends(require("tickets.skip")), if_match: str | None = Header(None)):
    organization_id = user.organization_id
    t = _ticket_or_404(db, ticket_id, organization_id, lock=True)
    _require_revision(db, t, organization_id, if_match)
    _audit(db, t, user, "status", t.status, "skipped")
    t.status = "skipped"
    _withdraw_approval(t)
    t.tonnage_confirmed = False
    t.price_snapshot_state = "pending"
    t.applied_unit_price = None
    t.applied_price_source = None
    t.approved_cost = None
    _clear_haul(t)
    db.commit()
    return _out(db, t, organization_id)


@router.get("/tickets/{ticket_id}/image")
def ticket_image(ticket_id: int, db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    t = _ticket_or_404(db, ticket_id, organization_id)
    image = storage.current().serve(t.crop_path, "image/png")
    if image is None:
        raise HTTPException(404, "The stored image for this ticket is missing.")
    return image


@router.get("/tickets/{ticket_id}/audit")
def ticket_audit(ticket_id: int, db: Session = Depends(get_db), organization_id: int = Depends(current_organization_id)):
    _ticket_or_404(db, ticket_id, organization_id)
    events = db.scalars(select(AuditEvent).where(AuditEvent.ticket_id == ticket_id).order_by(AuditEvent.id)).all()
    people = names_by_id(db, organization_id)
    # actor None means the change predates individual accounts; it is never
    # attributed after the fact to whoever owns the workspace today.
    return [
        {"field": e.field, "old": e.old_value, "new": e.new_value, "at": as_utc(e.created_at),
         "actor": people.get(e.actor_user_id) if e.actor_user_id else None}
        for e in events
    ]


@router.get("/batches/{batch_id}/export.xlsx", dependencies=[Depends(limited("exports"))])
def export_batch(batch_id: int, view_id: int | None = None, db: Session = Depends(get_db),
                 organization_id: int = Depends(current_organization_id)):
    from .records import view_choice
    if db.scalar(select(Batch.id).where(
        Batch.id == batch_id, Batch.organization_id == organization_id
    )) is None:
        raise HTTPException(404, "Batch not found")
    keys, labels = view_choice(db, organization_id, view_id, None)
    table = pricing_svc.rate_table(db, organization_id)
    query = export_svc.row_query().where(Ticket.batch_id == batch_id)
    data = export_svc.build_workbook(export_svc.rows(db, query, order=(Ticket.file_id, Ticket.source_page, Ticket.position)),
                                     names_by_id(db, organization_id), keys, price_of=lambda t: pricing_svc.effective_price_for(t, table)[0],
                                     labels=labels)
    return Response(
        data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="delivery-records-batch-{batch_id}.xlsx"'})
