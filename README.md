# LeadBeast Lite

LeadBeast Lite finds local businesses with a weak online presence, shows how weak it is with five
lights (Website, SEO, GMB, Content, AEO), ranks the weakest first, and gives a caller everything needed
for the call. **It never calls, emails or messages anyone by itself.** A person presses Call, and the
owner approves every email, which is handed off as a CSV file.

Built from the four documents in `../LeadBeast-Lite-Developer-Documents/`.

## Quick start (Windows, virtual environment)

```powershell
cd "c:\New LeadBeast\leadbeast-lite"
docker start lb-postgres            # or: docker compose up -d postgres
.\.venv\Scripts\Activate.ps1
copy .env.example .env               # already done on this machine
leadbeast migrate                    # runs as the database owner
leadbeast seed --sample-users        # source registry + sample accounts
leadbeast serve                      # http://127.0.0.1:8000
leadbeast worker                     # second terminal: runs campaign jobs
```

To create the venv from scratch: `python -m venv .venv` then `.\.venv\Scripts\pip install -e .[dev]`.

### Sample accounts (test only, change for real use)

| Role | Email | Password |
|---|---|---|
| Owner | owner@leadbeast.local | OwnerPass#2026 |
| Caller | caller@leadbeast.local | CallerPass#2026 |

Create real accounts with `leadbeast create-user you@company.com "Your Name" --role owner`.

## Live site on Vercel

See **[DEPLOY-VERCEL.md](DEPLOY-VERCEL.md)**. The website runs on Vercel, the data in a Neon PostgreSQL
database, and campaign runs on the office PC's worker (`deploy\start-worker.ps1`). `deploy\setup-cloud.ps1`
prepares the database, copies the local data and sets new passwords. The sample passwords below never work on
the live site.

## Docker

`docker compose up` starts `postgres`, `app` (port 8000; runs migrations and seeding on start), `worker` and a
daily `backup` (pg_dump into `./backups`, kept 14 days). `/healthz` returns database and queue status.
Set real values for `LB_SECRET_KEY`, `LB_APP_DB_PASSWORD` and the Postgres password in `.env` before real use.
The app refuses to start in prod with the default secret key or the default database password.

## Tests and quality gates

```powershell
$env:LB_ENVIRONMENT="test"; python -m pytest -q -p no:cacheprovider   # needs PostgreSQL on port 5433
ruff check src tests ; mypy src ; lint-imports
```

Last result on this machine: **118 passed, 0 skipped**.
`ruff`, `mypy` and `lint-imports` (4 contracts kept) are clean.

The tests create their own database `leadbeast_test`. The app side connects as the limited role, so the
"cannot update or delete evidence" tests are real. No test touches the internet: a fake web serves
sample sites.

## How it is built

| Part | Where |
|---|---|
| Config and the secret-key guard | `src/leadbeast/config.py` |
| Tables | `src/leadbeast/models.py`, migrations `alembic/versions/0001`–`0004` |
| Versioned packs (all weights and thresholds) | `packs/` (hashes in `packs/PUBLISHED.sha256`; publish a new version with `leadbeast publish-pack <name>/<version>.yaml`). Active: business360 1.0.0, visibility_gap 1.2.0, dialer 1.0.0 |
| Source registry, plan, policy gate | `src/leadbeast/sourcing/registry.yaml`, `plan.py`, `policy.py` |
| Fetcher (robots.txt, pacing, caps, SSRF guard) | `src/leadbeast/sourcing/fetcher.py`, `safety.py` |
| Collectors | `src/leadbeast/sourcing/collectors/`, website crawl in `sourcing/websites.py` |
| Dedupe | `src/leadbeast/sourcing/merge.py` |
| Evidence ledger (append only) | `src/leadbeast/evidence/` |
| Detectors | `src/leadbeast/detectors/online_presence.py` |
| Business 360 lights and ranking | `src/leadbeast/business360/` |
| Dialer board, words, AI checker | `src/leadbeast/dialer/` |
| Call outcomes, do-not-contact, approvals | `calls/`, `dnc/`, `outreach/` |
| Run job (six steps) | `src/leadbeast/campaigns/runner.py`, queue in `jobs.py` (Procrastinate) |
| API and screens | `src/leadbeast/web/` (FastAPI, Jinja + HTMX) |

### Safety in code

* Blocked sources (Google Maps, LinkedIn, Google Search scraping) have no collector, are refused by the policy
  gate even if a setting says On, and the fetcher refuses their URLs.
* Every fetch passes the SSRF guard on every redirect hop, obeys robots.txt (including Crawl-delay), waits at
  least 0.5 s between requests to one host, and caps pages per host.
* The app connects as `leadbeast_app`, which has no UPDATE, DELETE or TRUNCATE on `evidence` or
  `do_not_contact`. Triggers refuse UPDATE and DELETE on both tables for every role.
* Approval is locked (pending to approved happens once; one hand-off per draft).
* Paid keys are read from the environment by name (`key_ref`); the database never stores the value.
* `lint-imports` contracts: Business 360 never imports outreach or calls; the dialer never imports outreach;
  no email, SMS or calling library is imported anywhere.

## Decisions taken (recommended defaults, doc 1 section 8)

| ID | Default used |
|---|---|
| D1 | AI bot research is shown, Off, and its switch is disabled (`LB_AI_BOT_ALLOWED=false`) |
| D2 | GMB comes from an owner CSV import (Sources screen) or the paid Google Places source. Until then: "No listing data yet" |
| D3 | Call is a plain `tel:` link |
| D4 | Hand-off is a CSV file |
| D5 | Jinja + HTMX server pages |
| D6 | No AI model. The AI wording switch is there and says "Checker: rejected - no AI model is set up yet (decision D6). Standard wording shown instead." The checker itself is built and tested |

## Differences from the documents (please review)

1. **No existing repo.** The documents say to start from `Lead-Beast-dialer-board.zip`. It was not available, so
   everything was built from the documents. The "272 tests" target does not apply; this build has its own
   suite (see the test results below).
2. **Open map data** reads Overture Maps release files directly (DuckDB on the public bucket). OpenStreetMap's
   Overpass and Nominatim APIs were not used because their robots.txt disallow automated use of the API paths,
   and rule B6 says robots.txt is obeyed on every fetch. Overture queries take several minutes, so results are
   cached per release, Industry and area in `var/cache/`.
3. **Areas** come from `src/leadbeast/sourcing/areas.yaml` (Dallas, Fort Worth, Houston, Austin, San Antonio,
   Plano) or a typed box "south,west,north,east". A geocoder was not used for the same robots.txt reason.
4. **Roofing contractor licence list:** Texas has no state roofing licence, so this source reads City of Dallas
   roofing permits (open data). It starts Off, as the registry says; it was switched on for the live run.
5. **Business registry (state)** uses the Texas Comptroller open data API. From this machine `data.texas.gov`
   could not be reached, so in the live run it failed and the run carried on (which is what F3 asks).
6. **Website guessing.** For a business with no listed website, the crawler tries likely domains
   (`name.com`, `name-words.com`, `nameTX.com`) and accepts one only if the page names the business and its state
   (or shows its phone). Such facts are stored as `inferred` with lower confidence.
7. **Callers** can open Approvals to see their own drafts read-only (doc 3, 3.6). Doc 3 section 1 lists only three
   screens for callers; 3.6 needs this one too.
8. **"Not interested"** takes a business off the board (it leaves the working groups of `pick_desk`).
   It stays in Business 360.
9. **Migrations** are numbered 0001–0004 (there were no earlier ones). They create tables from the models after
   checking each does not exist, and downgrade cleanly.
10. **EvidenceAdded** is a direct job (`business360_refresh`) queued after a GMB import, not an outbox table.

## Live run (phase L6)

See `LIVE-RUN-REPORT.md`.
