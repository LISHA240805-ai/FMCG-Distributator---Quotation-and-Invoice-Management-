# FMCG Distributor Management PWA (Django)

Responsive, mobile-first Django PWA for FMCG distributors and wholesalers featuring a **Blue + Teal** design system (`#12304A` / `#0891B2` / `#14B8A6`), customizable per-user themes (Light / Dark / System + 5 accent themes), Distributor onboarding & authentication security, quotations with live preview and revisions, one-click conversion to GST invoices, atomic stock deduction with an immutable stock movement register, customer-specific pricing, payments & bill-wise ageing, Chart.js analytics, and audit logs.

Stack: Django 5, PostgreSQL (SQLite locally), Bootstrap 5, Chart.js, vanilla JS, xhtml2pdf, WhiteNoise, Gunicorn.

## Run locally

Needs Python 3.11+. From `fmcg_billing/`:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py load_demo --users  # demo customers, products and logins
python manage.py runserver
```

Open http://127.0.0.1:8000 and sign in with `admin` / `admin12345` (Admin) or `staff` / `staff12345` (Employee). Change demo passwords before real use.
Without `DATABASE_URL`, the app uses local SQLite (`db.sqlite3`). To use PostgreSQL locally, set `DATABASE_URL` (see `.env.example`).

### Run the tests

```bash
python manage.py test core
```

Covers:
- **Authentication & Distributor Onboarding:** Email/username login, login throttling, Remember Me, Distributor registration (`/distributor/register/` with 12-char password policy & pending admin approval), email verification (`/account/activate/...`), password reset (`/password-reset/`), and Admin approval/rejection.
- **Profile, Theme & Audit:** Profile updates, per-user Light/Dark/System & accent theme persistence and isolation across accounts, immutable `AuditLog` entries, invoice cancellation (stock restore), and payment reversal.
- **Business & GST Workflows:** Decimal calculation rules, CGST/SGST vs IGST splitting, amount in words, quotation revisions, atomic invoice stock deduction & rollback on shortage, immutable stock movement ledger (`Stock In`, `Stock Out`, `Sale`), payment status/overpayment/overdue logic, CSV product import, and role-based permissions.

## Responsive & PWA experience

- **Desktop (`>= 1024px`):** Deep navy sidebar (`#12304A`) grouped by Business, Inventory, Finance, Account, and Administration; white top header; split-screen Blue + Teal authentication pages; two-column quotation & invoice forms with sticky live preview.
- **Tablet (`768px–1023px`):** Collapsible slide-out navigation drawer, responsive tables, and stacked document preview.
- **Mobile (`<= 767px`):** Hamburger drawer + compact bottom navigation bar, single-column touch-friendly forms, responsive mobile cards, collapsible stock register filters, and offline draft persistence in `localStorage`.
- **PWA:** `/manifest.json`, `/sw.js`, `/offline/`, app icons, standalone mode, and `Install App` trigger (`beforeinstallprompt` + fallback instructions). Finalizing invoices, stock changes, and payments require an active connection.

## Render deployment preparation

`render.yaml` and `build.sh` are configured for Render Web Service + PostgreSQL:

- `buildCommand`: `./build.sh` (`pip install`, `collectstatic`, `migrate`, optional superuser & `load_demo`)
- `startCommand`: `gunicorn config.wsgi:application`
- `healthCheckPath`: `/healthz/`
- Persistent media path configurable via `MEDIA_ROOT`.
- Security headers (`SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS`) enabled automatically when `DEBUG=False`.
