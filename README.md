# Wallet-Based Per-Minute Session Billing

A Django REST Framework backend that manages consultation sessions billed
per minute from a prepaid user wallet. It covers JWT authentication with
USER/PROVIDER roles, wallet management with an idempotent mock recharge
flow, a strict session state machine, and race-safe per-minute billing.

## Technology Stack

- Python 3.12
- Django 5.2
- Django REST Framework 3.18
- djangorestframework-simplejwt (JWT auth)
- SQLite by default; PostgreSQL supported via environment variables

## Project Structure

```
config/          Django project settings and root URLs
accounts/        Custom user model (USER / PROVIDER roles), JWT auth endpoints
wallet/          Wallet, recharge transactions, wallet ledger entries
consultations/   Consultation sessions, billing records, billing service
common/          Shared utilities (lock-retry helper)
```

Business logic lives in `services.py` modules inside each app; views stay
thin and only handle HTTP concerns.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements.txt
cp .env.example .env   # then edit values if needed (optional)
python manage.py migrate
python manage.py runserver
```

Configuration is read from environment variables; a `.env` file in the
project root is loaded automatically via `python-dotenv` (`.env` is
gitignored — never commit real secrets). `.env.example` documents all
supported variables.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure dev key | Django secret key |
| `DJANGO_DEBUG` | `true` | Debug mode |
| `DJANGO_ALLOWED_HOSTS` | `*` | Comma-separated allowed hosts |
| `DB_ENGINE` | sqlite | Set to `django.db.backends.postgresql` for Postgres |
| `DB_NAME` / `DB_USER` / `DB_PASSWORD` / `DB_HOST` / `DB_PORT` | - | Postgres connection settings |

For PostgreSQL, install `psycopg[binary]` and set the `DB_*` variables.
SQLite needs no extra configuration.

## Configuration

Billing constants live in `config/settings.py`:

- `CONSULTATION_COST_PER_MINUTE` (default `10.00`) — default per-minute rate
- `MINIMUM_START_MINUTES` (default `5`) — minutes of balance required to start
- `MIN_RECHARGE_AMOUNT` / `MAX_RECHARGE_AMOUNT` — recharge bounds

## Authentication

JWT access/refresh tokens. Register, then log in:

```bash
curl -X POST http://localhost:8000/api/auth/register/ \
  -H "Content-Type: application/json" \
  -d '{"username": "alice", "password": "testpass123", "role": "USER"}'

curl -X POST http://localhost:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "alice", "password": "testpass123"}'
```

Use `Authorization: Bearer <access_token>` on all other endpoints.
`role` is `USER` or `PROVIDER`.

## API Endpoints

### Auth (`/api/auth/`)

| Method | Path | Description |
|---|---|---|
| POST | `/register/` | Register a user or provider (public) |
| POST | `/login/` | Obtain JWT access + refresh tokens (public) |
| POST | `/refresh/` | Refresh an access token (public) |
| GET | `/me/` | Current user profile |
| GET | `/providers/` | List providers (for session assignment) |

### Wallet (`/api/wallet/`)

| Method | Path | Description |
|---|---|---|
| GET | `/` | Current wallet balance |
| POST | `/recharge/` | Initiate a recharge `{ "amount": "50.00" }` |
| POST | `/recharge/callback/` | Mock provider callback `{ "reference": "...", "status": "success" }` |

The callback endpoint is unauthenticated (it simulates an external payment
provider webhook). It is idempotent: repeated `success` callbacks for the
same reference never credit the wallet twice. `status` must be `success`
or `failed`; unknown references and callbacks on finalized transactions
return `400`.

### Sessions (`/api/sessions/`)

| Method | Path | Description | Who |
|---|---|---|---|
| POST | `/` | Create a session `{ "cost_per_minute": "10.00" }` (optional) | USER |
| GET | `/` | List own sessions (users) / assigned sessions (providers) | both |
| GET | `/{id}/` | Session details | owner / assigned provider |
| POST | `/{id}/assign/` | Assign provider `{ "provider_id": 2 }` | owner |
| POST | `/{id}/accept/` | Provider accepts | assigned provider |
| POST | `/{id}/start/` | Start the session (requires 5 min balance) | owner |
| POST | `/{id}/end/` | End the session (bills pending minutes first) | owner / provider |
| POST | `/{id}/bill/` | Bill all elapsed payable minutes | owner / provider |
| GET | `/{id}/billing_records/` | Per-minute billing ledger | owner / provider |

Typical flow:

```bash
# 1. Recharge
curl -X POST .../api/wallet/recharge/ -d '{"amount": "100.00"}' -H "Authorization: Bearer $TOKEN"
# -> {"reference": "abc123", "status": "pending", ...}
curl -X POST .../api/wallet/recharge/callback/ -d '{"reference": "abc123", "status": "success"}'

# 2. Session lifecycle
curl -X POST .../api/sessions/ -d '{}' -H "Authorization: Bearer $USER_TOKEN"
curl -X POST .../api/sessions/1/assign/ -d '{"provider_id": 2}' -H "Authorization: Bearer $USER_TOKEN"
curl -X POST .../api/sessions/1/accept/ -H "Authorization: Bearer $PROVIDER_TOKEN"
curl -X POST .../api/sessions/1/start/ -H "Authorization: Bearer $USER_TOKEN"
curl -X POST .../api/sessions/1/bill/ -H "Authorization: Bearer $USER_TOKEN"
curl -X POST .../api/sessions/1/end/ -H "Authorization: Bearer $USER_TOKEN"
```

## Session State Machine

```mermaid
stateDiagram-v2
    [*] --> unassigned: user creates session
    unassigned --> assigned: owner assigns provider
    assigned --> accepted_by_provider: provider accepts
    accepted_by_provider --> in_progress: owner starts (>= 5 min balance)
    in_progress --> completed: user/provider ends
    in_progress --> completed: system ends (insufficient balance)
```

Any other transition returns `400` with a descriptive error. `ended_by`
records `USER`, `PROVIDER`, or `SYSTEM`; `end_reason` records why
(`user_request`, `provider_request`, `insufficient_balance`).

## Billing Model

- Only **complete elapsed minutes** are billed (`floor(elapsed_seconds / 60)`).
- Each billable minute produces one `BillingRecord`; the
  `(session, minute_number)` unique constraint makes billing idempotent.
- The wallet is debited once per billing call for the total of newly
  billed minutes, inside a single transaction with row locks.
- If the wallet cannot cover the next billable minute, the affordable
  minutes are billed, then the session is auto-completed with
  `ended_by=SYSTEM`, `end_reason=insufficient_balance`. Unpaid minutes
  are never charged and the balance never goes negative.
- `cost_per_minute` is fixed when the session is created and cannot
  change afterwards; `billed_minutes` / `total_billed` on the session
  track cumulative charges.

## Database ER Diagram

```mermaid
erDiagram
    USER ||--o| WALLET : has
    USER ||--o{ CONSULTATION_SESSION : owns
    USER ||--o{ CONSULTATION_SESSION : provides
    WALLET ||--o{ RECHARGE_TRANSACTION : has
    RECHARGE_TRANSACTION ||--o{ WALLET_ENTRY : credits
    WALLET ||--o{ WALLET_ENTRY : records
    CONSULTATION_SESSION ||--o{ BILLING_RECORD : bills
    CONSULTATION_SESSION ||--o{ WALLET_ENTRY : debits
```

Key constraints:

- `Wallet.user` — one wallet per user (`OneToOneField`)
- `RechargeTransaction.reference` — unique
- `BillingRecord (session, minute_number)` — unique per minute
- `WalletEntry.recharge` — unique: at most one credit entry per recharge
- `WalletEntry.session` — links billing debits back to their session
- `ConsultationSession` — partial unique constraint: one active
  (non-completed) session per user
- Check constraints: `Wallet.balance >= 0`, `RechargeTransaction.amount > 0`,
  `ConsultationSession.cost_per_minute > 0`, `total_billed >= 0`,
  `BillingRecord.amount > 0`
- All monetary values use `DecimalField`

## Running Tests

```bash
python manage.py test
```

49 tests cover: registration/login and validation, wallet balance,
recharge lifecycle and bounds, idempotent callbacks (including
concurrent duplicates), all session transitions, invalid-transition
400s, nonexistent-resource 404s, direct status-update rejection,
insufficient-balance start rejection (including the exact-minimum
boundary), mid-session wallet exhaustion, auto-end on unaffordable
minutes, per-minute rounding boundaries (30s/59s/60s/90s/120s/150s/180s),
duplicate billing, billing-after-completion, cross-user and
cross-provider isolation, single-active-session enforcement, fixed
per-minute cost, non-negative balances (API and DB constraint level),
and concurrent billing via threads (`TransactionTestCase`).

Note: the SQLite test database is file-backed (`test_db.sqlite3`)
so threaded tests share one database; it is deleted after the run.

## Implementation Notes

- **Transactions and locking.** Recharge callbacks, billing, and session
  transitions all run inside `transaction.atomic()` with
  `select_for_update()` row locks, so concurrent requests serialize
  correctly on PostgreSQL. On SQLite (a no-op for `select_for_update`),
  the unique constraints act as the backstop, and a shared
  `run_with_lock_retry` helper (`common/utils.py`) retries briefly on
  transient `database is locked` errors in both billing and recharge
  callbacks.
- **Idempotency.** Recharge callbacks return the existing transaction
  unchanged when it is already `success`, and a unique constraint on
  `WalletEntry.recharge` guarantees at most one credit ledger entry per
  recharge even under concurrent callbacks. Billing is idempotent
  through the `(session, minute_number)` unique constraint plus the
  locked `billed_minutes` counter.
- **Permissions.** JWT auth is the default; the session viewset filters
  querysets by role (users see their own sessions, providers see sessions
  assigned to them), and services re-validate ownership and state,
  returning `400` for invalid transitions and `403`/`404` for
  authorization failures.
- **No background workers.** Billing is synchronous per the assignment;
  no Celery/Redis dependency was introduced.

## AI Tool Usage Disclosure

This project was developed with AI assistance (Devin, by Cognition) under
the guidance and review of the author. The AI was used to:

- Propose the initial architecture, app structure, and data model
  (wallet ledger, recharge transactions, session state machine).
- Generate the first implementation of services, serializers, views,
  and the automated test suite.
- Assist with the technical audit: identifying the recharge
  double-credit race, adding database-level constraints, and proposing
  edge-case and concurrency tests.

All code was reviewed, understood, and verified by the author before
inclusion. The complete automated test suite (49 tests) was executed
locally and passes; concurrency behavior was additionally verified
with threaded tests against a real database.
