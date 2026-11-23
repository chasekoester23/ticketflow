"""Prepared extraction results for one designated interview-demo scan. SIMULATION.

When DEMO_MODE=true (development only) and an uploaded file's SHA-256 is exactly the
designated four-ticket PDF, its crops get the prepared values below instead of a
Gemini call. Every other file, and every file when DEMO_MODE is off, is read by the
configured provider as normal. Review, approval, pricing, invoices and export are
untouched: these records arrive as ordinary unapproved tickets.

The values were transcribed by a person from the handwritten scan
(scan_koeste12_2026-11-17-20-14-42.pdf). Each record's raw_extraction says
"simulated": true and names this module as its source, so it is never counted as
model output (workflow_evaluation skips it) and never presented as a Gemini read.
"""
from __future__ import annotations

import logging
import time

from ..config import settings
from .validation import ExtractedTicket

logger = logging.getLogger(__name__)

DEMO_PDF_SHA256 = "c91196a08aae5c7da50113fa9094dd13bf16d1a3d5ca31278e137bc4d31b2cdd"
SOURCE = "TicketFlow demo mode: prepared sample results transcribed from the scan, not a Gemini call"
# About as long as a real read, so the existing processing state shows.
DELAY_SECONDS = 2.5

_SUPPLIER = "Wabash Ridge Aggregates"
# (page, position in the 2x2 grid) -> values on that ticket, as handwritten.
PREPARED: dict[tuple[int, int], dict] = {
    (1, 0): {"ticket_number": "WR-41025", "delivery_date": "2026-11-20", "material_type": "#53 Stone",
             "tonnage": "24.50", "supplier": _SUPPLIER, "job_location": "Data Center",
             "quarry": "North", "truck_number": "412", "gross_lb": 76400, "tare_lb": 27400, "net_lb": 49000},
    (1, 1): {"ticket_number": "WR-41026", "delivery_date": "2026-11-20", "material_type": "#8 Stone",
             "tonnage": "22.10", "supplier": _SUPPLIER, "job_location": "Research Triangle Park",
             "quarry": "East", "truck_number": "589", "gross_lb": 72600, "tare_lb": 28400, "net_lb": 44200},
    (1, 2): {"ticket_number": "WR-41027", "delivery_date": "2026-11-20", "material_type": "#53 Stone",
             "tonnage": "18.40", "supplier": _SUPPLIER, "job_location": "Poughkeepsie Campus",
             "quarry": "South", "truck_number": "217", "gross_lb": 64800, "tare_lb": 28000, "net_lb": 36800},
    (1, 3): {"ticket_number": "WR-41028", "delivery_date": "2026-11-20", "material_type": "#8 Stone",
             "tonnage": "25.75", "supplier": _SUPPLIER, "job_location": "Research Center",
             "quarry": "West", "truck_number": "304", "gross_lb": 78100, "tare_lb": 26600, "net_lb": 51500},
}


def enabled() -> bool:
    """Never in production, whatever DEMO_MODE says (startup also refuses that pairing)."""
    return settings.demo_mode and settings.ticketflow_env == "development"


def is_simulated(raw) -> bool:
    return isinstance(raw, dict) and raw.get("simulated") is True


class PreparedReader:
    """Stands in for the extractor for one designated file. All its crops finish
    together, about DELAY_SECONDS after the file starts, however many threads read."""

    def __init__(self, file_id: int):
        self.file_id = file_id
        self.ready_at = time.monotonic() + DELAY_SECONDS

    def reader_for(self, key: tuple[int, int]):
        values = PREPARED.get(key)
        if values is None:
            return None  # a slot with no prepared record goes to the real reader

        def read(_image):
            wait = self.ready_at - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            raw = {**values, "simulated": True, "source": SOURCE}
            extracted = ExtractedTicket.model_validate({k: values.get(k) for k in ExtractedTicket.model_fields})
            logger.info("demo_extraction_simulated", extra={"file_id": self.file_id, "slot": list(key)})
            return extracted, raw

        return read


def prepared_reader(file) -> PreparedReader | None:
    if not enabled() or file.sha256 != DEMO_PDF_SHA256:
        return None
    return PreparedReader(file.id)
