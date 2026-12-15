# Deploy LeadBeast Lite on Vercel

How it fits together:

| Part | Runs on |
|---|---|
| The website: all seven screens, login, Dialer board, Approvals, CSV downloads | **Vercel** |
| The data | **Neon** PostgreSQL (free plan), created from Vercel's Storage tab |
| Campaign runs (2–7 minutes each) | **This PC**. Pressing Run on the live site queues the run; the worker on this PC picks it up and the results appear on the live site |

Vercel functions stop after a short time and keep nothing on disk, so long runs cannot happen there. Everything else works on Vercel.

## One-time setup (about 10 minutes)

### 1. Create the database

1. Vercel dashboard → **Storage** → **Create Database** → **Neon** → choose the free plan and a region near you → **Create**.
2. Open the new database and find its **connection string**. It starts with `postgresql://` or `postgres://` and
   contains `neon.tech`. In Neon's own dashboard, click **Connect** on the project page.
3. Copy it. You paste it in the next step; don't share it anywhere else.

If Vercel offers to connect the database to the project, that's fine. It adds `DATABASE_URL`-style variables
that LeadBeast ignores. LeadBeast uses the `LB_...` variables from step 2.

### 2. Prepare the database from this PC

Docker Desktop must be running (the local database holds the data to copy).

```powershell
cd "c:\New LeadBeast\leadbeast-lite"
.\deploy\setup-cloud.ps1
```

It asks for:
* the connection string from step 1 (hidden while you type),
* a **new password** for the Owner account and one for the Caller account. The live site does not accept the
  sample passwords in the README.

It then runs the migrations, copies all local data (so the live site shows the same results as this PC), and
writes two private files (both git-ignored; never push or share them):
* `deploy\vercel-env.txt`: the settings for Vercel
* `.env.cloud`: the settings for the worker on this PC

### 3. Push the code

Push this folder to GitHub as you did before. The new files Vercel needs are `index.py`, `requirements.txt`,
`.python-version` and `.vercelignore`.

### 4. Deploy

On the Vercel **New Project** page (Application Preset: FastAPI, Root Directory `./`):

1. Open **Environment Variables**.
2. Open `deploy\vercel-env.txt` in Notepad, copy everything **below the two `#` lines**, and paste it into the
   first **Key** box. Vercel splits it into the six variables:
   `LB_ENVIRONMENT`, `LB_DATABASE_URL`, `LB_APP_DB_ROLE`, `LB_APP_DB_PASSWORD`, `LB_SECRET_KEY`, `LB_MONTHLY_SPEND_CAP`.
3. Leave **Build and Output Settings** as they are.
4. Click **Deploy**.

If the project was already deployed without these variables, add them under **Project → Settings →
Environment Variables**, then **Deployments → ⋯ → Redeploy**.

### 5. Check

Open the live URL and log in as `owner@leadbeast.local` with the new password from step 2. The Overview,
Business 360 and Dialer board show the same 50 Dallas roofers as on this PC.
`https://<your-url>/healthz` should show `"database": "ok"`.

## Every day

* **Calling, logging outcomes, drafts, approvals, CSV downloads, Do not contact:** all on the live site. Nothing
  else is needed.
* **New sourcing runs:** start the worker on this PC and leave its window open:
  ```powershell
  cd "c:\New LeadBeast\leadbeast-lite"
  .\deploy\start-worker.ps1
  ```
  Then press **Run sourcing** on the live site. Until the worker picks it up, the screen says "Queued. Waiting
  for the worker…". A run takes about 2 minutes (7 the first time for a new area). The worker may print a
  "Skipping signal handling" line; that is normal on Windows.

## Good to know

* The data copy is **one-time**. After setup, the live site and this PC's local copy are separate. Use the live
  site from then on. Re-running `setup-cloud.ps1` replaces the cloud data with the local data, after asking.
* Change a password later: put the `.env.cloud` values into the PowerShell environment (as `start-worker.ps1` does)
  and run `.\.venv\Scripts\leadbeast.exe set-password owner@leadbeast.local`.
* Vercel's **Hobby** plan is meant for personal, non-commercial use. For business use, Vercel's Pro plan is the
  right one.
