# FinSight — Personal Finance & Investment Intelligence Platform

A full-stack personal finance app: expense tracking, budgeting, investment
portfolio tracking, goal planning, an analytics/health-score engine, alerts,
and downloadable PDF/Excel reports.

## What's included (all 4 milestones)

| Milestone | Status | Highlights |
|---|---|---|
| 1 — Core Finance Management | ✅ | Auth (OTP email verification), profile setup, expense/income tracking, categories, budgets, CSV import, recurring transactions, dashboard |
| 2 — Investment & Goal Planning | ✅ | Live price lookup (stocks/ETFs/mutual funds), portfolio & asset allocation, goals with auto/manual contributions |
| 3 — Intelligence & Insights | ✅ | Financial health score, personalized budget recommendations, spending pattern analysis, alerts/notifications |
| 4 — Reporting & Finalization | ✅ **new** | PDF & Excel report export, CSRF protection on every form, security headers, DB indexes for performance |

## Quick start

```bash
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000/register**.

No email setup required to try it: if `SMTP_EMAIL`/`SMTP_APP_PASSWORD`
aren't set, the app runs in **dev mode** — your verification code and
password-reset link are shown on-screen and printed to the console instead
of emailed. To send real emails, copy `.env.example` to `.env` and fill in
a Gmail address + [app password](https://myaccount.google.com/apppasswords).

## What's new in this pass (Milestone 4 + hardening)

- **Reports page** (`/reports`) — pick any month, see a full financial
  summary (income/expenses/savings/net worth, category breakdown, budget
  utilization, portfolio, goals, transactions), and download it as a
  polished **PDF** or a multi-sheet **Excel workbook** (Overview,
  Transactions, Budgets, Investments, Goals).
- **CSRF protection** on all 25 forms across the app (session-bound token,
  validated on every POST) — verified with an automated test that a forged
  submission is rejected.
- **Security headers & cookie hardening**: `HttpOnly`/`SameSite` session
  cookies, `X-Content-Type-Options`, `X-Frame-Options`, upload size cap.
- **Database indexes** on every hot query path (transactions by user/date,
  budgets by user/month, etc.) so the dashboard, analytics, and reports
  stay fast as transaction history grows.
- Registration/password-reset no longer hard-fails without SMTP configured
  (dev-mode fallback described above).

## Tech stack

- **Backend:** Flask, SQLite (via `sqlite3`), Werkzeug (password hashing)
- **Reports:** ReportLab (PDF), OpenPyXL (Excel)
- **Frontend:** Server-rendered Jinja2 templates, Chart.js for charts —
  no build step required
- **Email:** SMTP (Gmail) with a safe no-op/dev-mode fallback

## Project structure

```
app.py                  All routes, business logic, DB schema/migrations
templates/               Jinja2 templates (one per page)
  base.html               Shared layout, sidebar nav, design system (CSS)
  reports.html             Milestone 4: Reports page
  ...
requirements.txt
.env.example
```

## What's new in this pass (deployment readiness + brute-force protection)

- **Login/registration/OTP/password-reset are now rate-limited** (Flask-Limiter):
  e.g. 15 login attempts / 10 min, 10 OTP attempts / 10 min, 8 registrations /
  hour per IP. Verified with an automated test that hammers `/login` and
  confirms a 429 kicks in after the limit.
- **Fixed a real deploy-blocking bug**: database setup only ran inside
  `if __name__ == "__main__"`, which never executes under a production WSGI
  server — deploying via gunicorn would have started with zero tables. It now
  runs on import, and this is verified by actually running the app under
  gunicorn and confirming `users.db` gets created.
- **`Procfile`** added (`web: gunicorn app:app`) — ready for Render, Railway,
  Heroku-style platforms out of the box.
- **`/healthz`** endpoint added for hosting-platform liveness checks.

## What's new in this pass (AI-powered insights + pie chart)

- **AI-worded budget recommendations & alerts** — if you set `GROQ_API_KEY`
  (free, no credit card required — get one at
  [console.groq.com/keys](https://console.groq.com/keys)), the wording of
  each recommendation/alert is rewritten by a Groq-hosted Llama model in a
  single batched API call — more specific, varied, and prioritized than
  the fixed templates. Numbers (like potential savings) always come from
  the rule-based calculation, never from the AI, so nothing about your
  finances is ever hallucinated. Alerts additionally have a rule-based
  fallback (fixed thresholds on budget % used / goal deadline proximity)
  that kicks in automatically if the AI call fails for any reason — so a
  missing key or an API hiccup never means zero alerts, just less
  varied wording.
- **"Spending by Category" on the Insights → Spending Analysis tab is now
  a pie chart** — kept intentionally compact (230px, bottom legend) so it
  doesn't dominate the panel, using the app's existing brand color
  palette (the same blues/greens/golds/purples already used for stat
  cards and asset allocation elsewhere) so it fits the interface. The
  Dashboard's own category chart is unchanged — still the horizontal bar
  chart it always was.



This app is a standard Flask app with a Procfile, so it works on most
"push a git repo, get a URL" platforms (Render, Railway, Fly.io, PythonAnywhere,
etc.). Rough steps for **Render** (has a free tier, straightforward for a
Flask + SQLite app):

1. Push this project to a GitHub repo.
2. On Render: **New → Web Service**, connect the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app`
5. Add environment variables (Render dashboard → Environment):
   - `SECRET_KEY` — a long random string (e.g. `python -c "import secrets; print(secrets.token_hex(32))"`)
   - `FLASK_ENV=production` — enables secure cookies
   - `SMTP_EMAIL` / `SMTP_APP_PASSWORD` — optional, see below
6. Deploy. Render gives you a public URL automatically.

**Note on SQLite in production:** it's file-based, so on most platforms the
database resets on every redeploy unless you attach persistent disk storage
(Render: "Disks" in the service settings, mount at e.g. `/data` and point
the app at it). Fine for a demo/small-scale deployment; for something
longer-lived, consider migrating to hosted Postgres eventually.

### Setting up real email (optional)

The app works fully without this — OTP codes and reset links just show
on-screen instead of being emailed. To send real emails:

1. Use a Gmail account (or adapt `smtplib` config in `app.py` for another provider).
2. Turn on 2-Step Verification on that account.
3. Create an [App Password](https://myaccount.google.com/apppasswords) (16 characters, no spaces).
4. Set `SMTP_EMAIL` to the Gmail address and `SMTP_APP_PASSWORD` to that app password.

## What's new in this pass (new features + a real bug fix)

- **Fixed a real bug in price refresh**: if you held the same stock across
  two separate lots (e.g. bought TCS twice at different prices), the
  batched price-refresh only updated one of them — a ticker→ID map was
  overwriting on collision. Fixed so all holdings of the same ticker get
  updated, verified with a dedicated test.
- **Custom categories** (`/categories`) — categories used to be fixed at
  signup. You can now add your own (e.g. "Pets", "Subscriptions") and
  delete unused ones. A category can't be deleted while it's still
  referenced by a transaction, budget, or recurring transaction — verified
  with a test that confirms in-use categories are protected.
- **CSV export** of transactions, respecting whatever search/filter is
  currently applied on the Expenses page — a quick way to back up or
  work with your data outside the app, complementing the existing CSV
  import and the monthly PDF/Excel reports.

## What's new in this pass (profile page redesign)

- **Profile page rebuilt** — it previously rendered as a bare, unstyled form
  (it was the only page in the app not wrapped in the `.panel` card styling
  everything else uses, which is why it looked broken/inconsistent). Now it
  has: an avatar/initials header with name, email, and role badge; quick
  stats (transactions logged, investments tracked, active goals, member
  since); and three organized panels (Personal Information, Security,
  Account Details).
- **New feature: change password from the app** — there was previously no
  way to change your password except the "forgot password" email flow.
  Added a proper in-app change-password form (current password required,
  new password validated against the same strength rules as registration,
  rate-limited). Verified end-to-end: after a successful change, the old
  password stops working and the new one logs in correctly.

## Before you present / deploy

1. Set a real `SECRET_KEY` (don't use the default dev key).
2. Optionally set `SMTP_EMAIL` / `SMTP_APP_PASSWORD` for real emails.
3. Optionally set `GROQ_API_KEY` (free — see
   [console.groq.com/keys](https://console.groq.com/keys)) for AI-worded
   budget recommendations and alerts (falls back to rule-based text/logic
   if unset).
3. Set `FLASK_ENV=production` once you're serving over HTTPS (enables
   secure cookies).
4. For a live deployment, run behind `gunicorn` (or similar) rather than
   Flask's dev server: `pip install gunicorn && gunicorn app:app`.
5. `users.db` is created automatically on first run — back it up before
   any redeploys if you want to keep demo data.
