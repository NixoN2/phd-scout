# Research UI Design

**Date:** 2026-03-04
**Status:** Approved

## Problem

The research pipeline (`research.py`) and CSRankings import (`parsers/csrankings.py`) are CLI-only. Users must drop to the terminal to import professors or build research profiles. The goal is to expose both workflows in the existing web UI.

## Approach

Option A: new "Import" tab + inline research controls in the Directory tab. Matches the existing tab pattern, keeps everything in one place.

---

## Data & API

### CSRankings data source

Fetch three files from the CSRankings GitHub repo on demand, cache in memory with a 1-hour TTL:

- `csrankings.csv` — faculty: name, affiliation, homepage, dblp url
- `country-info.csv` — institution → country mapping
- Area/venue taxonomy JSON — area hierarchy with conference venues

Filtering (country, area, venue, year range, min_pub, min_adj) happens in Python after fetching.

### New endpoints

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/csrankings` | Fetch + filter CSRankings. Params: `country`, `area`, `venue`, `min_pub`, `min_adj`. Returns filtered professor list. |
| POST | `/api/professors/import` | Bulk upsert selected professors into DB. Body: array of professor objects. |
| POST | `/api/research` | Start background research job. Body: `{ids: [1,2,3]}` or `{all: true}`. Returns `{job_id}`. 409 if a job is already running. |
| GET | `/api/research/stream` | SSE stream. Emits `progress` events `{id, name, status, fit_score}` as each professor finishes. Emits `done` when complete. |

---

## UI

### Directory tab changes

- Checkbox column (leftmost) — hidden until at least one checkbox is checked or "select mode" is active
- Bulk toolbar strip appears above the table when any checkbox is ticked: `[ ☐ Select All ]  [ Research Selected (n) ]`
- "Research All Unresearched" button in the controls bar (always visible)
- Per-professor "Research" button inside the expanded detail panel
- Green pip (●) pulses while that professor is being actively researched; turns red on failure
- SSE events update pip state and fill in h-index/fit-score live, no page reload

### Import tab (new, 3rd tab)

Two-column layout: narrow filter panel on the left, wide preview table on the right.

**Filter panel:**
- Country multiselect (searchable)
- Area tree — collapsible hierarchy matching CSRankings (AI > ML/Vision/NLP, Systems > Architecture > venues, etc.)
- Year range (start–end)
- Min publications / Min Adj numeric inputs
- "Search CSRankings" button

**Preview table:**
- Columns: checkbox, Name, University, Country, Areas, Pubs, Adj
- Header "Select All / Deselect All" checkbox
- Already-imported professors shown grayed out with an "already imported" badge
- Count line: "247 found · 18 already imported · 34 selected"
- "Import Selected (n)" button at bottom

### Toast + live progress

- Research starts → toast slides in bottom-right: "Researching 12 professors…"
- SSE progress events → toast updates: "Researching 12 professors… (4/12 done)"
- Completion → toast turns green: "Done. 12 profiles updated." Auto-dismisses after 4s
- Error → toast turns red with message

---

## Architecture

### File changes

| File | Change |
|------|--------|
| `serve.py` | Add 4 endpoints, SSE handler, background job state, CSRankings in-memory cache/fetcher, switch to `ThreadingMixIn` |
| `research.py` | Add `run_job(ids, progress_queue)` function that iterates professors and pushes progress events onto a queue |
| `static/index.html` | Import tab, checkbox column, bulk toolbar, toast component, SSE client |

No new files required.

### Concurrency

Switch `HTTPServer` to use `ThreadingMixIn` (one-line change, no new deps) so the SSE stream connection does not block other requests.

Background research runs in a single `threading.Thread`. A module-level dict tracks per-professor job state. A `queue.Queue` bridges the background thread to the SSE handler.

### Error handling

- CSRankings fetch failure → inline error message in Import tab filter panel
- Individual professor research failure → SSE emits `{id, status: "failed"}`, pip turns red
- Job already running → POST /api/research returns 409, UI shows "Research already running" toast
- SSE client disconnect → background thread continues; reconnect resumes from current state via polling `/api/research/status`
