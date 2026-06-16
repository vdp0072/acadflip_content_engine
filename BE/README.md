# Backend

This directory is the backend home for the content generation service.

Run it from the repository root:

```bash
python -m BE.main
```

Environment variables:

- `ACADFLIP_CHECKPOINT_ROOT`
- `ACADFLIP_OUTPUT_ROOT`
- `ACADFLIP_CORS_ORIGINS`
- `DATABASE_URL`
- `OPENAI_TIMEOUT_SECONDS` (default: `180`)
- `OPENAI_REQUEST_RETRIES` (default: `2`)
- `ACADFLIP_ADMIN_USER` (default: `admin`)
- `ACADFLIP_ADMIN_PASSWORD` (default: `Pixa123`)
- `ACADFLIP_ADMIN_TOKEN` (default: local development token)

Local Postgres:

```bash
docker compose up -d postgres
./venv/bin/python -m pip install -e .
export DATABASE_URL=postgresql://acadflip:acadflip@localhost:5432/acadflip
export OPENAI_TIMEOUT_SECONDS=180
export OPENAI_REQUEST_RETRIES=2
./venv/bin/python -m BE.main
```

When `DATABASE_URL` is set, jobs, checkpoints, and artifacts are persisted in Postgres. Without it, the backend keeps the file-backed development fallback.

Import existing file-backed data:

```bash
python -m acadflip_content_api.import_files_to_postgres \
  --database-url "$DATABASE_URL" \
  --checkpoint-root .acadflip_checkpoints \
  --output-root output
```
