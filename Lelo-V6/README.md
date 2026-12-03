# Lelo — V6 — 3D turquoise redesign

## Quick start

Extract all files first. On Windows with Python 3.13 installed, double-click `START-LELO.bat`. The launcher creates a virtual environment, installs the pinned dependencies, starts the server, and opens the browser once the health endpoint responds. Keep the terminal window open. Do not open `static/index.html` as a standalone website; it needs the backend. For real registration, copy `settings.example.bat` to `settings.local.bat` and fill in real SMTP, admin, operator and support settings before restarting. Never upload the local settings file.

The site begins empty by design. The screenshots show the empty marketplace with test email configuration; no live listings are included.


A server-backed, multi-user marketplace for hourly rental of local resources. This package replaces the earlier browser-storage prototype. The database starts empty; there are no seed accounts, listings, transactions or fake reviews. Test fixtures run in an isolated temporary database.

## Launch scope

- Real account registration, email verification and password reset through a configured SMTP service; passwords are scrypt-hashed and session tokens are stored hashed.
- Hosts upload actual photos, set whole-hour daily availability and integer INR hourly pricing. Listings require administrator approval. Exact address and phone numbers are excluded from public API responses; don't include private details in public descriptions/photos.
- Customers search by city, area, title or category, save listings, reserve available hours, cancel future reservations and see host contact/directions after confirmation. Time zone: Asia/Kolkata. Single-day bookings up to 90 days ahead. One listing represents one independently bookable resource.
- Atomic SQLite transactions prevent overlapping confirmed bookings, including simultaneous requests. Price is calculated and checked on the server. Hosts can pause, edit, remove listings subject to outstanding bookings, and view reservations.
- **Payment at time of use directly to host** (cash or a method agreed by both parties). No payment is collected by Lelo. Hosts can report receipt after a reservation starts; these are explicitly unverified reports, not bank settlement data. There is no online gateway, commission collection, escrow, payout, refund or KYC integration.
- Moderation dashboard, listing reports, support contact, draft policies and public resource illustrations (not fabricated listing photos).

## Run locally (Windows PowerShell)

Extract the ZIP. Open PowerShell inside the folder that contains `app.py`.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:IDLE_BASE_URL = 'http://localhost:8000'
$env:IDLE_ADMIN_EMAIL = 'YOUR_REAL_ADMIN_EMAIL'
$env:IDLE_SUPPORT_EMAIL = 'YOUR_REAL_SUPPORT_EMAIL'
$env:IDLE_OPERATOR = 'YOUR_LEGAL_OPERATOR_NAME'
$env:SMTP_HOST = 'YOUR_SMTP_HOST'
$env:SMTP_PORT = '587'
$env:SMTP_USER = 'YOUR_SMTP_USER'
$env:SMTP_PASSWORD = 'YOUR_SMTP_PASSWORD'
$env:SMTP_FROM = 'YOUR_VERIFIED_SENDER_EMAIL'
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000. You may omit SMTP variables to inspect the UI, but new accounts cannot register until email is configured. Replace the placeholders using your email provider's secure credentials. Don't put credentials in GitHub. SMTP on port 587 uses STARTTLS; port 465 uses TLS. Configure sender domain and delivery according to your provider. Register the configured admin email and verify ownership to access Moderation from Account. No default administrator password exists. Use a different email account for host and renter.

## Publish on Render (recommended initial single-instance deployment)

1. Create a private GitHub repository and push the extracted source files (the folder containing `render.yaml` must be the repository root). `.gitignore` excludes the local database and environment files.
2. Create a Render Blueprint using that repository: https://dashboard.render.com/ . The included blueprint defines a paid web service with persistent disk `/var/data`, one worker and `/health` health check. Review the displayed cost before deploying. A free ephemeral filesystem is not suitable for this database.
3. Configure all secret environment values requested by the blueprint. `IDLE_BASE_URL` must equal the actual HTTPS site origin with no path, e.g. `https://YOUR-SERVICE.onrender.com`. If not assigned until deployment, update it immediately in Environment and redeploy before registering anyone. Use actual operator/support/admin details and valid SMTP credentials. Confirm the selected host permits outbound SMTP to your provider. Registration is blocked in production if core operator/SMTP settings are absent. HTTPS is required for production secure cookies.
4. Register and verify the admin. Test registration and password recovery with real inboxes. Approve a legitimate host listing; create a real reservation from a separate authorized test account, cancel it and confirm data remains after service restart. Do not invite the public until these checks pass.
5. Review all policies with qualified local counsel, establish support, privacy request handling, host permission verification and dispute handling. Limit launch categories to resources you can moderate responsibly. Arrange automated encrypted off-site backups and restore testing. SQLite and photo blobs require a persistent disk. Take consistent backups using SQLite's online backup API, not copying an active DB file alone. Monitor disk usage and abuse. This initial architecture is single-instance; migrate to a shared database/object storage before horizontal scaling.

Render docs: https://render.com/docs/disks and https://render.com/docs/blueprint-spec .

## Payment roadmap

If you require online UPI/card checkout with automated platform commission and vendor payouts, apply for an appropriate marketplace payments product (e.g. Razorpay Route: https://razorpay.com/route/). Complete merchant onboarding/KYC, linked-account onboarding and payout/refund policies. Implement server-side orders, signature and captured-status verification, webhook reconciliation, refunds and payout reconciliation. Do not collect money into an ordinary payment gateway account and assume marketplace payout approval. This package intentionally has no fabricated checkout or financial records.

## Verification

`python -m unittest -v test_app` uses isolated temporary data and a captured test email callback. It does not deliver real emails. Covers account verification and recovery, permission checks, approval, photo retrieval, public address protection, simultaneous reservations, price tampering, self-booking, cancellation, saved resources, reports, pause and database persistence across connections.

UI was exercised with headless Chromium and the actual HTTP API through a test-only fetch bridge because direct browser navigation was blocked by the environment. Sign in, host creation, admin publish, renter reservation and cancellation, sign out and 390px mobile width were checked; no JavaScript page errors observed. This does not certify live browser cookie behavior, actual SMTP, public deployment, hardware devices, online payment or a security audit. Before launch: validate HTTPS cookies, CSP, real email links, accessibility, real devices, backup/restore and production configuration. The included policy text is a starting point, not legal advice or compliance certification.

## V3 changes and test scope

Updated responsive design and custom neighbourhood illustration; setup banner and launcher; server-supplied availability, disabled expired or occupied time options, recalculated totals, double-submit guard, strict whole-hour date validation, bounded request body reading, and email work moved off the main event loop.

Run `python -m unittest -v test_app` for API regression. Install Playwright separately (`pip install playwright`) and set `CHROMIUM_PATH` to an installed Chromium browser, then run `python test_browser.py` for the isolated browser regression. The browser test uses a bridge to the real FastAPI app, captured email tokens and temporary data, not real SMTP or native browser-cookie transport. Its screenshots are written to the path specified by the test script. The Windows launcher itself was not executed on Windows. No real online payments, production hosting, domain, live SMTP or security audit are verified.

## V5 rebrand
Lelo is the selected working brand; trademark and domain clearance are required before public release. Public UI, page title, legal copy, email subjects, deployment service name and Windows launcher were updated. Existing IDLE_* settings, database filename, cookie and request header names are retained intentionally for compatibility. Start using START-LELO.bat.

## V6 redesign
The approved turquoise/yellow concept is implemented as responsive HTML/CSS, with a cropped generated 3D illustration used only as decorative artwork. Search fields, category cards and sign-up are real interactive controls. Date and optional start-time filtering checks for at least one bookable future hour in the database, within 90 days; the booking form still validates the full selected interval at confirmation. Location search is text-based, not GPS distance. No demo listings are shipped.

The V6 automated backend regression and 18 isolated Chromium checks passed. See QA-REPORT.txt. Public hosting, live SMTP, native cookie transport, payment processing, Windows execution and physical devices remain unverified.
