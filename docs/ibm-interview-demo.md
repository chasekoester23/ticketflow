# Interview demo: IBM Infrastructure Development — Demo

All sample data: Wabash Ridge Construction (fictional contractor), IBM (fictional sample customer), Wabash Ridge Aggregates (fictional supplier).

The demo runs on its own database in `backend/demo_workspace/`. Your real `backend/ticketflow.db` and `backend/storage/` aren't opened by anything below.

## What's seeded

- **History:** 24 approved deliveries, WR-40987 to WR-41010, dated Nov 2–13, 2026.
- **Materials and rates:** #53 Stone at $18.75/t and #8 Stone at $22.40/t (illustrative).
- **Sites:** four job sites, matching the handwritten tickets.
- **Totals:** 492.820 t and $9,930.86.
- **How seeded rows are marked:** **Approved by** reads `SAMPLE DATA (seeded history)` and **Source file** reads `SAMPLE-seeded-history-<date>.pdf`. Each scan image is a printed card with a red `SAMPLE - SEEDED RECORD, NOT A SCAN` banner.
- **Scale details:** truck, quarry, gross and tare are on each card and in `backend/demo_workspace/ibm-demo-seeded-scale-tickets.csv`. Net tons = (gross − tare) ÷ 2000, exactly.
- **Not seeded:** WR-41025 to WR-41028. You upload these live. Their rows show your real file name and **Demo Presenter** as the approver.

## Start the demo (three terminals)

Stop any TicketFlow backend or worker that's already running, because they use port 8000 and the real database.

```bash
# 1. Reset (also run this before every rehearsal)
cd backend && source .venv/bin/activate
python scripts/ibm_demo.py reset

# 1. then start the API in the same terminal
eval "$(python scripts/ibm_demo.py env)"
uvicorn app.main:app --port 8000
```

```bash
# 2. Worker (does the reading)
cd backend && source .venv/bin/activate
eval "$(python scripts/ibm_demo.py env)"
DEMO_MODE=true python scripts/run_worker.py
```

### Demo mode (prepared extraction, no live Gemini call)

With `DEMO_MODE=true` on the worker, only `scan_koeste12_2026-11-17-20-14-42.pdf` is affected. TicketFlow recognises it by its SHA-256 hash, and its four crops get prepared values instead of a Gemini call, after about 2.5 seconds. The values were transcribed from the handwriting and are in `backend/app/services/demo_extraction.py`.
- The tickets arrive as normal unapproved tickets. Review, edits, approval, pricing, invoices and export are all the real code.
- Each record's stored raw extraction says `"simulated": true`, and its source says "not a Gemini call". Accuracy evaluation skips them.
- Any other upload goes to Gemini as usual.
- Demo mode is off by default. It works only with `TICKETFLOW_ENV=development`, and a production configuration refuses to start with it.
- Say out loud that this extraction uses a prepared sample, not a live API call.

**Back to real Gemini:** start the worker without `DEMO_MODE=true`. If the configured model is busy, use `GEMINI_MODEL=gemini-3-flash-preview EXTRACTION_CONCURRENCY=2 python scripts/run_worker.py`.

**Before Nov 20:** the tickets are dated 11/20/2026, so until then each one shows "Date is in the future" and can't be approved. That is the real check. On the day it clears.

```bash
# 3. Frontend
cd frontend && export PATH=/usr/local/bin:$PATH && npm run dev
```

Open http://localhost:3000 and sign in as `demo-presenter` / `demo-presenter`.

- **Reset:** stop terminals 1 and 2, then run `python scripts/ibm_demo.py reset`. It refuses while the demo database is open.
- **Check state:** `python scripts/ibm_demo.py check`. It prints seeded totals plus each live ticket's status and any extraction error.

## Walkthrough (about 8 minutes)

1. **Dashboard.** "24 approved loads across four sites, 492.8 tons, $9.9k of #53 and #8 stone. Everything is labelled sample data."
2. **Records.** Filter by material (#8 Stone) and a date range, then search a site name. Point out **Approved by: SAMPLE DATA (seeded history)**.
3. **Upload & Review.**
   - Choose the project, choose **AI extraction**, choose **Four tickets per page (2×2)**, and enter **4** as the paper count.
   - Upload the scan of WR-41025 to WR-41028.
   - "The page is split into four, and each quarter is read by Gemini separately."
4. **Scan check.** It confirms that 4 tickets were found against the 4 you said were on the paper.
5. **Review each ticket.**
   - The scan sits beside the fields, and **As read** keeps what Gemini returned, apart from any correction.
   - Correct anything misread.
   - "Tonnage is never trusted automatically. A named person accepts each ticket, and the price locks at that moment."
   - If a ticket number looks like a truck or job number, the warning appears, because WR-4xxxx is this supplier's pattern.
6. **Duplicate protection.**
   - Uploading the same scan again and trying to approve it is blocked: an identical scan can't be approved twice.
   - The same supplier and ticket number asks for confirmation before approval.
7. **Back to Records and Export.**
   - The live rows show your file name and Demo Presenter. The seeded rows show SAMPLE DATA.
   - The Excel export has a Delivery Records sheet and a Summary sheet, with totals by supplier, material and job location.

**If extraction fails:** the ticket shows **failed** with the reason, and so does `ibm_demo.py check`. Say so plainly, use **Retry**, or enter the values by hand from the scan. Nothing is hidden or pre-filled.

**Accuracy:** handwriting accuracy hasn't been measured on real supplier tickets. Today's four are your own handwriting.
