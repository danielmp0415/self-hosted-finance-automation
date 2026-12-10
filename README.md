# Self-hosted finance automation

🇪🇸 [Leer en español](README.es.md)

A self-hosted personal finance system running on Docker. It combines a budgeting app ([Sure](https://github.com/we-promise/sure)), an automation engine ([n8n](https://n8n.io)), a custom bank-statement reader and encrypted backups that verify themselves.

Everything runs locally: financial data never leaves the machine, except as an encrypted backup.

**Status:** phases 1–2 (infrastructure, accounts, categories and historical import) are done; phase 3 (cash expense logging) is in progress. See the [roadmap](#roadmap).

## What it does

- **Imports bank statements with no silent errors.** The reader (`lector/`, Python + FastAPI) turns the bank's PDF, TXT, CSV and Excel files into transactions. It checks the running balance line by line and the totals printed at the bottom of the statement. If a single line is missing or duplicated, the statement is rejected and nothing is imported.
- **Reconciles different sources.** The transaction report has the merchant name but no balance; the official PDF statement has the balance but no merchant. The reader cross-checks both and only accepts the report if it matches the official statement.
- **Merges months and overlapping reports** for the same account without duplicating transactions, using each official statement as an anchor.
- **Encrypted, scheduled and verified backups** with restic (Backblaze B2 or Google Drive). Any backup can be restored into temporary databases to prove it works.
- **Scripts for the Sure API**: create the category tree, upload imports for review before publishing them, and record cash withdrawals that have no detail. All of them are idempotent and print a plan before changing anything.

## Architecture

| Service | Image | Role |
|---|---|---|
| `web`, `worker` | `ghcr.io/we-promise/sure` | Finance app and background jobs (Rails + Sidekiq) |
| `db` | `postgres:16` | One instance with two isolated databases: Sure and n8n |
| `redis` | `redis:7-alpine` | Sidekiq queue |
| `n8n` | `n8nio/n8n` | Automations; talks to Sure only through its API (`http://web:3000`) |
| `lector` | built from `./lector` | Statement reader and validator (no published ports) |
| `backup` / `restore` | built from `./backup` | restic: backup, verification and restore |

```
                ┌──────────── internal Docker network ──────────┐
   browser ──►  │  Sure (web/worker) ◄── API ── n8n ──► lector  │
 (127.0.0.1)    │        │                       │              │
                │        └──── Postgres ◄────────┘    Redis     │
                │                 │                             │
                │              backup ──► restic (encrypted) ──►│──► B2 / Google Drive
                └───────────────────────────────────────────────┘
```

## Design decisions

- **One Postgres, two databases, two users.** Each user can only connect to its own database: n8n cannot read Sure's data directly and has to go through the API.
- **Custom backup instead of Sure's built-in one.** Sure's backup covers only Sure, unencrypted. This one covers Sure, n8n, the volumes and the configuration, all encrypted, with 7 daily / 4 weekly / 12 monthly retention and `restic check`.
- **Built for a machine that isn't always on.** On startup, if the last successful backup is older than 24 h, it backs up right away. Sidekiq gets a wide grace period to catch up on scheduled jobs it missed.
- **Pinned versions**, never `latest`. Every image has arm64 and amd64 variants, so the same `docker-compose.yml` runs on both.
- **Named volumes and `name: finanzas`.** Data does not depend on the folder or the machine, which makes moving to another host a backup-and-restore.
- **The reader would rather fail than import wrong data.** A statement with errors produces no CSV, and every error says which line it is on and by how much it is off.
- **Idempotent writes.** Transactions created through the API carry an `external_id` and a `source`, so re-running a script (or reprocessing after a restore) never creates duplicates. Imports are uploaded unpublished, to be reviewed in Sure first.

## Security

- Ports are published only on `127.0.0.1`; the reader publishes none.
- `scripts/init-env.sh` generates every key with `openssl rand` and creates `.env` with mode 600. `.env` is never committed.
- `.gitignore` excludes `.env` and any bank file (PDF, CSV, XLS, TXT, OFX…).
- `scripts/revisar-antes-de-subir.sh` checks what is staged without printing any secret: forbidden file names, files over 500 KB, real `.env` values copied into other files, known token patterns and the commit author's email. Install it as a pre-commit hook after cloning (hooks are not versioned):

  ```bash
  printf '#!/bin/sh\nexec bash scripts/revisar-antes-de-subir.sh\n' > .git/hooks/pre-commit
  chmod +x .git/hooks/pre-commit
  ```
- Scripts ask for the Sure API key without echoing it.

## Getting started

Requirements: Docker (Desktop or Engine) with about 4 GB of memory. Developed on WSL2 (Ubuntu) with Docker Desktop.

```bash
git clone https://github.com/danielmp0415/self-hosted-finance-automation.git finanzas
cd finanzas
sh scripts/init-env.sh          # creates .env with random keys
```

Fill in `.env`: the time zone (`TZ`), the bank details for the reader (`LECTOR_MONEDA`, `LECTOR_SIMBOLO`, `LECTOR_PAIS`, `LECTOR_CIUDADES`) and the backup destination (see below). Keep a copy of `.env` in a password manager: without `RESTIC_PASSWORD` the backups cannot be read, and without the `ACTIVE_RECORD_ENCRYPTION_*` keys Sure's encrypted data cannot be read.

```bash
docker compose up -d --build
docker compose ps
```

- Sure: <http://localhost:3010>. After creating your account, close sign-ups in *Settings → Self-Hosting → Onboarding → Closed*.
- n8n: <http://localhost:5678>

### Backup destination

**Backblaze B2 (S3 API):** create a private bucket and an *Application Key* restricted to that bucket.

```
RESTIC_REPOSITORY=s3:https://<bucket-endpoint>/<bucket>/finanzas
AWS_ACCESS_KEY_ID=<keyID>
AWS_SECRET_ACCESS_KEY=<applicationKey>
```

**Google Drive (rclone):** create your own Google client ID and run `rclone authorize "drive" "CLIENT_ID" "CLIENT_SECRET" --drive-scope drive.file`. With `drive.file`, the token can only see files created by this app.

```
RESTIC_REPOSITORY=rclone:gdrive:finanzas-backup
RCLONE_CONFIG_GDRIVE_CLIENT_ID=<client id>
RCLONE_CONFIG_GDRIVE_CLIENT_SECRET=<client secret>
RCLONE_CONFIG_GDRIVE_TOKEN='{"access_token":"...","refresh_token":"...",...}'
```

### Backups

```bash
docker compose run --rm backup init       # create the encrypted repository (once)
docker compose run --rm backup now        # manual backup
docker compose run --rm backup verify     # restore into temporary databases and check it
docker compose run --rm backup snapshots
docker compose run --rm backup status
```

After that, the `backup` container works on its own: a daily backup from `BACKUP_HOUR`, retention, and `restic check`. Its state is written to `status.json`, which n8n can read to alert when there has been no successful backup for more than 48 h. Failure alerts are moving to email (see the roadmap); `backup.sh` still includes an optional Telegram notifier that stays off unless configured.

### Restore

```bash
docker compose stop web worker n8n backup
docker compose run --rm restore latest    # or a snapshot ID
docker compose up -d
```

`restore` refuses to continue if there are open connections, warns if the Sure or n8n versions differ from the backup's, asks for a typed confirmation, and leaves the backup's configuration in `./restored-config/<date>/` so it can be compared with the current `.env`.

## Statement reader

See [`lector/README.md`](lector/README.md). It is written for one specific bank's formats (called *BancoXYZ* here); the currency, symbol, country and the cities the bank appends to merchant names are configured in `.env`. The structure carries over to other banks: one reader per format returning a common model (`Estado` → `Transaccion`), validations that produce readable errors, and a CSV output ready to import into Sure.

## Tests

```bash
cd lector
pip install -r requirements.txt pytest httpx
python -m pytest -q
```

The tests use made-up statements in the same format as the real ones, with a fictional currency and country (`XYZ`, `X$`, `XY`).

## Project structure

```
.
├── docker-compose.yml
├── .env.example               configuration template (no secrets)
├── backup/                    backup, verify and restore image and script (restic)
├── postgres/initdb/           creates the n8n database and user
├── lector/                    statement reader and validator (FastAPI)
│   ├── lector/                extractos.py, conciliar.py, unir.py, servidor.py
│   └── tests/
└── scripts/
    ├── init-env.sh            generates .env with random keys
    ├── revisar-antes-de-subir.sh   pre-commit secret check
    ├── crear_categorias.py    category tree in Sure
    ├── subir_importacion.py   uploads a CSV to Sure without publishing it
    └── efectivo_sin_detalle.py     monthly expense for undetailed cash withdrawals
```

Code, comments and messages are in Spanish.

## Roadmap

| # | Phase | Status |
|---|---|---|
| 1 | Docker Compose stack: Sure + n8n + encrypted backups | ✅ Done |
| 2 | Accounts, category tree and historical import with the statement reader | ✅ Done |
| 3 | Cash expenses from a Google Form, processed by n8n into Sure (with "undo") | 🚧 In progress |
| 4 | Card transactions from the bank's email notifications, with rules | Planned |
| 5 | AI-assisted categorization | Planned |
| 6 | Automatic reconciliation against official statements, with email reports | Planned |
| 7 | Investment tracking | Planned |
| 8 | Dashboards (read-only database user) | Planned |
| 9 | Move to a dedicated Linux host through backup and restore | Planned |

Why a Google Form instead of a chat bot for cash: the form requires Google sign-in and records who sent each entry, so n8n can accept only the owner's account, while a bot can be messaged by anyone. It also works when the computer is off; n8n catches up when it starts. System alerts (failed or stale backups, reconciliation reports) go by email, only when needed.
