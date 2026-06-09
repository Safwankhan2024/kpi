# KPI Tracker

KPI Tracker is a Django-based KPI data collection and monitoring platform. The current foundation includes a custom user model, project and KPI domain models, a reusable KPI formula layer, CSV-first import workflow services, Celery task wiring, and Django admin registration.

## Current Scope

The project currently provides the backend foundation for:

- Custom roles with a dedicated `users.User` model
- Project and project membership management
- Reusable KPI formulas stored as JSON
- User-facing formula library for creating and browsing formulas
- User-facing KPI measurement builder with inline field definitions (no admin required)
- KPI definitions, field definitions, and data record storage
- CSV-first upload, field mapping, dry run, and confirmation workflow
- Async CSV dry-run and final-import Celery tasks
- Backward-compatible JSON import orchestration through the same service layer and Celery
- Admin management for all core models
- User-facing login page and role-based frontend workspace
- User-facing project creation page for Project Managers and Admins (no admin interface required)
- Role and membership protected dashboard and project pages
- Environment-based settings via `.env`
- Health check endpoint at `/health/`

All core KPI setup operations (projects, formulas, KPI measurements, field definitions, CSV imports, and dashboards) are available through the user-facing application. The Django admin remains available for superusers needing direct model access.

## Stack

- Python 3.11+
- Django 5.1
- Django REST Framework 3.15
- django-environ
- Celery 5.4 with Redis
- PostgreSQL-ready via `psycopg2-binary`
- Gunicorn for deployment

## Project Layout

```text
kpijazan/
├── Dockerfile
├── entrypoint.sh
├── worker.py
├── kpijazan/            # Project settings, URLs, WSGI/ASGI, Celery bootstrap
├── users/               # Custom user model and admin
├── projects/            # KPI, project, import, and service layer code
├── manage.py
├── requirements.txt
├── .env.example
└── README.md
```

## Quick Start

### 1. Create and activate a virtual environment

PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Create your environment file

```powershell
Copy-Item .env.example .env
```

Default development settings use SQLite. You can switch to PostgreSQL later by updating `DATABASE_URL`.

### 4. Apply migrations

```powershell
.\venv\Scripts\python.exe manage.py migrate
```

### 5. Create an admin user

```powershell
.\venv\Scripts\python.exe manage.py createsuperuser
```

### 6. Run the development server

```powershell
.\venv\Scripts\python.exe manage.py runserver
```

Open:

- Admin: `http://127.0.0.1:8000/admin/`
- Login: `http://127.0.0.1:8000/accounts/login/`
- Dashboard: `http://127.0.0.1:8000/app/dashboard/`
- Health check: `http://127.0.0.1:8000/health/`

## Frontend Access Model

The app now includes a role-aware frontend with a custom login page and protected routes.

- Anonymous users are redirected to `/accounts/login/` when accessing app pages.
- `ADMIN` users can access all app workspaces.
- `PROJECT_MANAGER` users can access dashboard, project detail, management, and data-entry workspaces for assigned projects.
- `DATA_ENTRY` users can access dashboard, project detail, and data-entry workspaces for assigned projects.
- `VIEWER` users can access dashboard and read-only project detail for assigned projects.

Current frontend routes:

- `/accounts/login/` (custom login page)
- `/accounts/logout/`
- `/app/dashboard/`
- `/app/projects/`
- `/app/projects/<slug>/`
- `/app/projects/<slug>/manage/`
- `/app/projects/<slug>/data-entry/`
- `/app/projects/<slug>/data-entry/<job_id>/mapping/`
- `/app/projects/<slug>/data-entry/<job_id>/preview/`

## Environment Variables

The repository includes `.env.example` with the expected keys:

- `DEBUG`
- `SECRET_KEY`
- `ALLOWED_HOSTS`
- `CSRF_TRUSTED_ORIGINS`
- `DATABASE_URL`
- `DATABASE_CONN_MAX_AGE`
- `STATIC_ROOT`
- `MEDIA_ROOT`
- `CELERY_BROKER_URL`
- `CELERY_RESULT_BACKEND`
- `REDIS_URL`
- `USE_X_FORWARDED_HOST`
- `SECURE_SSL_REDIRECT`
- `SESSION_COOKIE_SECURE`
- `CSRF_COOKIE_SECURE`
- `SECURE_HSTS_SECONDS`
- `SECURE_HSTS_INCLUDE_SUBDOMAINS`
- `SECURE_HSTS_PRELOAD`

Example SQLite setting:

```env
DATABASE_URL=sqlite:///db.sqlite3
```

Example PostgreSQL setting:

```env
DATABASE_URL=postgres://postgres:postgres@localhost:5432/kpijazan
```

## Useful Commands

Run Django checks:

```powershell
.\venv\Scripts\python.exe manage.py check
```

Create migrations after model changes:

```powershell
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
```

Run a Celery worker for imports:

```powershell
celery -A kpijazan worker -l info --pool=solo
```

The `--pool=solo` flag is recommended for local Windows development.

Run project tests:

```powershell
.\venv\Scripts\python.exe manage.py test projects.tests
```

## commonS Deployment

This repository is now aligned with the `commonS` platform layout in [e:\commonS\README.md](e:\commonS\README.md) and [e:\commonS\scripts\onboard_site.sh](e:\commonS\scripts\onboard_site.sh). The important compatibility points are:

- The app builds from a root-level `Dockerfile`
- The image starts through `entrypoint.sh`
- Django honors `DATABASE_URL`, `REDIS_URL`, `STATIC_ROOT`, and `MEDIA_ROOT`
- Proxy-aware settings are enabled for Traefik/HTTPS deployments
- A root-level `worker.py` is present so the optional worker service in `commonS` can run without extra glue

### Expected commonS flow

1. On the server, onboard the site from the `commonS` repo:

```bash
./scripts/onboard_site.sh your-domain.example kpijazan
```

2. Place this repository at the generated app path expected by `commonS`:

```text
commonS/apps/kpijazan-app/
```

3. Bring up the generated site compose file:

```bash
docker compose -f apps/sites/kpijazan/compose.yml up -d --build
```

### What commonS provides

- Shared PostgreSQL service on the internal `backend` network
- Shared Redis service on the internal `backend` network
- Traefik for TLS termination and host routing
- NGINX sidecar for `/static/` and `/media/`
- Site-specific env file with DB credentials and Redis index

### What this app now expects in production

- `DATABASE_URL` from the generated site env file
- `REDIS_URL` from the generated site env file, with optional `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` overrides
- `STATIC_ROOT=/app/staticfiles`
- `MEDIA_ROOT=/app/media`
- Mounted volumes for `/app/staticfiles` and `/app/media`

### Worker service

If you enable the optional worker container in the generated `commonS` compose file, this repo now supports the default command pattern directly:

```yaml
command: python worker.py
```

That worker will use the same Django settings, PostgreSQL database, and Redis broker/result backend as the web container.

## Core Domain Models

- `User`: custom auth model with role choices (`ADMIN`, `PROJECT_MANAGER`, `DATA_ENTRY`, `VIEWER`)
- `Project`: project container with slug, status, and membership support
- `ProjectMembership`: user-to-project assignment
- `KPIFormula`: reusable JSON formula definition
- `KPIMeasurement`: KPI metadata, targets, unit, category, and formula link
- `FieldDefinition`: schema for expected input fields per KPI
- `DataRecord`: raw KPI submissions with calculated values and status
- `ImportJob`: async import tracking for CSV/JSON jobs, field mapping metadata, dry-run payload, progress, and failures

## Service Layer

The current service layer lives under `projects/services/`:

- `evaluator.py`: safe recursive evaluation for formula JSON
- `importer.py`: shared row validation/coercion/formula evaluation plus CSV and JSON import flows
- `template_generator.py`: JSON template generation from field definitions
- `charts.py`: entity-based KPI aggregation using stored calculated values

## Development Notes

- The project uses `users.User` as `AUTH_USER_MODEL`, so that migration must remain the first auth-related schema in the project.
- `calculated_value` is stored on write/import rather than recalculated on every read.
- CSV-first data-entry pages are server-rendered and enforce dry-run confirmation before final commit.
- JSON import tasks remain supported for backward compatibility.
- Gunicorn is included for deployment targets; local Windows development should use `runserver`.

## Next Steps

The next planned slices are:

1. Implement real data-entry and import UI flows (replace current workspace placeholders)
2. Add DRF serializers/views with role- and membership-scoped API permissions
3. Add chart drill-down pages using existing KPI aggregation services
4. Expand tests across services, Celery task behavior, and role edge cases
