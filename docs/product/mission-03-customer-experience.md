# Mission 03: customer experience and pilot readiness

Branch `feature/customer-experience`, from `feature/website` (which already contains all of `feature/document-intake`, PR #43, plus the marketing site). This is the persistent record of the mission: objectives, findings, priorities, acceptance criteria and progress.

## Objective

Make Quarvera feel like software a contractor can use on their own. The goal is better, not bigger: fix what gets in the way of the core workflow, the first day of a new company, and field use on a phone, without weakening review or financial safeguards.

## How the audit was done

Everything was run in an isolated copy, never against development data:
- a copy of the fictional Ridgeline Civil demo workspace (about 2,500 tickets, 6 projects, 45 invoices);
- a brand-new empty company, "Cedar Bend Excavating (TEST)";
- its own API, worker and production web build on separate ports, with AI reading turned off.

The audit then covered:
- every screen at 1440×900 (desktop), 820×1180 (tablet) and 390×844 (phone), in Chrome, signed in as the demo owner and as the new company's owner;
- load time, horizontal overflow, console errors, word count and screenshots for each screen;
- the review screen walked as a reviewer would use it;
- the code behind each finding.

## Status of earlier missions

- **Mission 01 (PRs #40, #41, #42):** merged into main.
- **Mission 02 (PR #43, `feature/document-intake`):** integrated and verified, but **not merged**. This branch carries it.
- **Mission 02's own open list** (from `docs/product/mission-02-document-intake.md`) still stands:
  - a PDF over the page or pixel limit is accepted, then fails in the worker;
  - an identical re-upload is read again;
  - one failed read marks the whole batch failed;
  - supplier suggestions aren't shown in the review form;
  - there's no drawing tool for adding a missed region;
  - there's no byte-level upload progress on phones.

## Audit findings

The baseline is strong:
- no console errors on any screen at any size;
- no horizontal overflow anywhere;
- every screen loads in about 1 s on the demo data;
- the review screen is dense, keyboard-first, and puts the scan beside the form.

The problems are concentrated in a few places.

| # | Finding | Who it hurts | Severity |
|---|---|---|---|
| F1 | **A new company lands on a page of zeros.** The setup guidance is a collapsed one-line strip above $0.00 cards and four empty panels. All 8 setup steps look equally required, but only 3 are needed to see value: a project, an upload, an approval. | Every new customer, on day one | High |
| F2 | **Phone intake buries the camera.** The first thing on a phone is "Drop scanned tickets here" (you can't drop on a phone), then explanatory text and a warning badge. "Take a photo of a ticket" is a secondary button further down. | Superintendents and foremen in the field | High |
| F3 | **A PDF over the page or pixel limit is accepted, then fails later in the worker.** Invoice PDFs are checked at upload; ticket PDFs aren't. | Anyone uploading a long scan | High |
| F4 | **The same file uploaded twice is read twice.** That costs AI reads and fills the queue with duplicates to dismiss. | Office staff; the AI bill | High |
| F5 | **Cost figures are clipped on phones.** On the Overview at 390 px, "$1,118,874.87" and "$1,400,092.71" run past their cards. | Managers checking costs on a phone | Medium |
| F6 | **The Review Queue badge disagrees with the page.** The sidebar says 158, which counts all projects. With 25-101 selected, the queue shows 39. | Everyone | Medium |
| F7 | **Rates & Pricing shows a red "Remove" link on every row.** That's 25 destructive links at once, beside the names. The rate form is also squashed: the Material and "Applies to" dropdowns are a few characters wide. | Office managers and accounting | Medium |
| F8 | **The duplicate warning names the other ticket ("batch 71, page 10, ticket 2") but gives no way to open it.** | Reviewers | Medium |
| F9 | **Delivery Records says "Review →" on every row, including verified records.** | Everyone | Low |
| F10 | **On phones, the project tab row is cut off ("D…") with no sign that it scrolls.** | Field users | Low |
| F11 | **The supplier memory works but isn't shown in the review form.** It suggests a supplier's usual material from 3+ approved tickets. | Reviewers | Medium |

What was checked and is already sound:
- phone photos are turned upright from their EXIF orientation;
- HEIC files are refused with instructions;
- the review action bar stays pinned on phones;
- an approved scan can't be approved twice;
- every company is isolated, tested route by route;
- backups and a restore drill exist.

## Priorities and acceptance criteria

| ID | Work | Acceptance criterion (measurable) |
|---|---|---|
| P1 | First-run experience (F1) | A company with no approved ticket sees a "Get started" panel at the top of the Overview, with the steps open. It shows the next step as a button, and separates the 3 steps needed for a first approved record from the optional ones. It never shows the $0 cost cards or empty charts before there's data. Once there's an approved ticket, it's the normal dashboard. Browser-checked for a new company and for the demo company. |
| P2 | Phone intake (F2) | At 390 px the first thing below the page title on Document Intake is "Take a photo" (camera) and "Choose files", then the project. The drop zone and the long text are desktop only. Camera capture still uses `capture="environment"`. Browser-checked at 390 and 1440 px. |
| P3 | Refuse oversized PDFs at upload (F3) | A ticket PDF over `MAX_PDF_PAGES`, or over the pixel limits, is refused when uploaded, with a 413 and the same wording as the worker. Nothing is stored and no job is queued. Backend tests. |
| P4 | Refuse repeat uploads (F4) | Uploading a file whose exact bytes are already in an active batch for the same company is refused with a 409 naming that batch. Re-uploading after the earlier batch failed or was deleted still works. Other companies are unaffected. Backend tests. |
| P5 | Phone cost figures (F5) | No cost figure overflows its card at 390 px on the Overview, project report or Trucking. Browser-checked. |
| P6 | Review Queue badge (F6) | The badge matches the queue the page shows: the selected project's count when a project is selected, all projects otherwise. Browser-checked on both. |
| P7 | Pricing (F7) | "Remove" is quiet (neutral, still a real button with a confirmation) and the rate form's fields are usable at 1440 and 1080 px. Browser-checked. |
| P8 | Linked duplicates and record labels (F8, F9) | The duplicate warning links to the batch it names. Verified rows say "Open", rows waiting say "Review". |
| P9 | Phone tabs (F10) | The project tab row shows that it scrolls when it overflows. |
| P10 | Lifecycle verification | One automated test runs a whole project across two companies, with: history imported from a spreadsheet; hand-entered and corrected tickets; a duplicate; a delivery with no rate, priced later; a mid-period rate change; hourly trucking with standby; an invoice that bills a higher rate and one that bills a ticket never delivered. Delivery records, the project report, analytics and the Excel export all agree to the cent, and the other company sees nothing. |
| P11 | Regression | Backend suite green on SQLite (and PostgreSQL when available); type check clean; the production build passes; the existing browser suite passes. |

Deliberately not in scope:
- automatic approval of anything, or bulk approval;
- weakening any review or price-lock safeguard;
- new feature areas;
- paid infrastructure or deployment.

## Progress

| ID | State | What changed | Evidence |
|---|---|---|---|
| Audit | Done | 21 screens × 3 sizes walked, plus a new empty company and the review screen | Findings above |
| P1 First run | Done | A company with nothing approved sees "Get started" instead of $0 cards and empty charts. It shows the 3 steps to a first verified record, with the current one as the button ("Create a project →", "Upload tickets →", "Review and approve →"). Optional setup sits on one line under "When you're ready". It can be hidden, and comes back from the footer link. Companies with data are unchanged. | `app/page.tsx`; `m03-first-run.spec.mjs` (3 tests); screens 1 and 5 |
| P1b Paste a list | Done | The bulk setup import already existed in the API (`/api/setup/import/*`) but had no screen, though the setup text promised it. "Paste a list" is now on Projects and on the Suppliers and Materials panels. You paste from Excel, see what each line would do (added / already on file / repeated), then add. Nothing is saved before the second step. | `app/PasteList.tsx`; `m03-first-run.spec.mjs` |
| P2 Phone intake | Done | On phones and tablets: "Take photo" (the camera, `capture=environment`) as the main button beside "Choose files". Then the project, then "Upload options" folded with a one-line summary of the choices. The drop area, long descriptions and the spreadsheet link are desktop only. | `UploadPanel.tsx`; `mobile-intake.spec.mjs` updated (4 tests); screen 2 |
| P3 Oversized PDFs | Done | A ticket PDF over `MAX_PDF_PAGES` or the pixel limits is refused at upload, in the worker's own words, all or nothing. Damaged or locked PDFs still go to the worker, which records them as failed files. That record is what keeps a scan check and its invoice comparison incomplete, so it isn't skipped. | `splitter.check_pdf`; `test_upload_guards.py` (3 tests); 2 existing tests updated to the earlier refusal |
| P4 Repeat uploads | Done | The exact same file already in an active batch of the same company is refused (409) and named ("monday.pdf is already in batch #12"). The same file twice in one selection is refused too. A file whose earlier upload failed can be sent again. Other companies are unaffected. | `test_upload_guards.py` (5 tests). Test PDFs are now distinct files, like real scans (`sample_data.py`); the scan-image duplicate guards are still exercised. |
| P5 Phone figures | Done | Cost and summary figures scale to the screen on phones. Measured at 390 px: every Overview figure is exactly its box's width, at 19.5 px. Before, two were 173 px in a 157 px box. | `globals.css`; screen 3 |
| P6 Review badge | Done | The sidebar badge is the Review Queue total for the project being shown, so it matches the queue: 39 for 25-101, 158 for all projects. | `AuthShell.tsx` `ReviewBadge` |
| P7 Pricing | Done | "Remove" is neutral grey (red on hover), still with a confirmation, on Pricing and trucking rates. The rate form is two even rows: fields are 150 to 267 px at 1440 (Material and "Applies to" were a few characters). | `pricing/page.tsx`; screen 4 |
| P8 Links and labels | Done | The duplicate warning links each batch it names, opening a new tab to compare. The records register says "Open" for verified and skipped rows, and "Review" for the rest. | `ReviewForm.tsx`, `records/page.tsx`. Measured: 20 Open, 30 Review |
| P9 Phone tabs | Done | Project and section tab rows fade at the edge when they scroll, and the current tab is scrolled into view. | `ProjectBar.tsx`, `globals.css`; screen 2 |
| F11 Supplier memory | Done | "Usual for this supplier: …" is offered under material and job location when 3 or more approved tickets from that supplier all agree. It's only a suggestion: a click applies it, and it never replaces a value read from the ticket. | `ReviewForm.tsx` (the backend already sent `usual_*`) |
| P10 Lifecycle | Done | The full demo lifecycle was re-run on this branch in an isolated copy: about 2,500 tickets, trucking and 45 invoices entered through the API, with independently calculated expected results. | `verify_demo.py`: **34 of 34 figures match** |
| P11 Regression | Done | SQLite, PostgreSQL, browser (with accessibility), type check, lifecycle | See Verification |

Also reviewed, no change needed:
- **Hourly shift entry on a phone:** a single column of 12 large fields with no sideways scroll. Today's date isn't pre-filled on purpose: times on a time sheet aren't guessed.
- **The review screen:** keyboard-first, scan beside the fields, actions pinned on phones.
- **Phone photo orientation:** handled by EXIF transpose.

## Verification (this branch, 2026-12-02)

| Check | Result |
|---|---|
| Backend, SQLite | **1,788 passed**, 37 skipped, 3 xfailed, 0 failed (Mission 02: 1,780; the 8 new upload-guard tests) |
| Backend, PostgreSQL 16 | **1,812 passed**, 13 skipped, 3 xfailed, 0 failed (Mission 02: 1,804) |
| Browser suite, production build, with axe accessibility checks | **371 passed**, 1 skipped (the opt-in timing benchmark), 0 failed |
| Full lifecycle (demo seed through the API, about 2,500 tickets, trucking, 45 invoices; isolated copy) | `verify_demo.py` **34 of 34** figures match the independently calculated results |
| Every screen at desktop, tablet and phone, before and after | 63 of 63: no console errors, no sideways scroll |
| Type check | Clean |

Tests changed, and why:
- **`public_pages.spec.mjs`:** the homepage's hero link is now `#film`, from the website change on `feature/website`. That change had broken this test, and it wasn't caught there.
- **`mobile-intake.spec.mjs`:** now checks the new phone layout ("Take photo", "Choose files", folded options).
- **Two page-limit tests:** now expect the earlier refusal at upload.
- **One approval-guard test:** sends the repeated page inside a longer scan instead of the identical file.
- **`sample_data.py`:** makes each generated PDF a distinct file.

No test was loosened. Every scan-level duplicate and approval guard is still exercised.

## Pilot readiness: updated assessment

| Criterion | Before Mission 03 | Now |
|---|---|---|
| A new company reaches its first verified record without help | Possible but unguided: a one-line strip above $0 cards, 8 equal-looking steps, and bulk setup only through the API | **Guided:** 3 steps with a button each, optional steps separate, and bulk lists can be pasted |
| A field user can photograph and upload tickets on a phone | Yes, but the camera was a secondary button below the fold | **Camera first,** options folded |
| Long or huge PDFs | Accepted, then failed minutes later | **Refused at upload** with the reason |
| The same file uploaded twice | Read again (AI cost), duplicates queued | **Refused,** naming the batch |
| Numbers readable on a phone | Two Overview figures clipped | All fit (measured) |
| Figures consistent across screens | Badge 158 vs queue 39 | Consistent |
| Totals correct end to end | 34 of 34 (Mission 02) | 34 of 34 on this branch |

Remaining blockers before the first real contractor, in order. None is a code defect found in this audit; most need you.
1. **Hosted pilot setup (you):** Railway `api` and `worker`, PostgreSQL, R2 storage, a capped Gemini key. Set `APP_ENVIRONMENT=pilot`, then run one backup and restore drill there. `docs/deploy/readiness.md` §3 has the exact list.
2. **Real, permissioned tickets:** nothing in this repo can measure handwriting accuracy, faint-scan thresholds or real review time. It's still the most valuable next step.
3. **Accounts:** no email invitations or password reset by email; owners hand out one-time passwords (Team page). That's workable for a pilot company of a few people, but not beyond.
4. **Independent security review** before production, not before a supervised pilot (`SECURITY_PRELAUNCH.md`).
5. **Company creation** is a founder action (`scripts/create_company.py`). That's fine for a pilot; self-serve sign-up waits for pricing.

## Decisions and trade-offs

- **Repeat uploads are refused, not silently re-read.** Refusing costs one sentence of friction in the rare legitimate case. Re-uploading after a failure still works, and a mis-filed batch is moved with "Change project". Silent re-reading costs AI money and a queue of duplicates every time it happens.
- **Only size limits are checked at upload.** A damaged or locked PDF still goes to the worker, because its failed-file record is what keeps scan checks and invoice comparisons honestly incomplete.
- **First-run guidance replaces the dashboard only while there's nothing to show,** and can be hidden. The established dashboard is unchanged.
- **No new feature areas.** Paste a list and the supplier suggestions were existing backend capability that the interface hadn't shown.

## Recommended next priorities

1. Run 50 to 100 real, permissioned tickets through the hosted pilot setup. Measure accuracy and review time, and calibrate faint-slot thresholds.
2. Email invitations and password reset (the account gap that limits growing a pilot company).
3. Mission 02's remaining intake items:
   - the first ticket shouldn't wait for every page to be drawn;
   - one failed read shouldn't mark the whole batch failed;
   - byte-level upload progress on phones;
   - a drawing tool for a missed ticket region.
4. Merge PR #43 (`feature/document-intake`) and this branch once you've reviewed them. Then switch the marketing deploy to `main`.
