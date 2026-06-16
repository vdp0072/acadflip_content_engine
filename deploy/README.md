# Server Deployment

This deployment runs:

- `frontend`: nginx serving the React build and proxying `/api` to the backend
- `backend`: FastAPI/uvicorn
- `postgres`: Postgres 16 with a named Docker volume

## 1. Prepare The Server

Install Docker and the Docker Compose plugin on the server.

```bash
docker --version
docker compose version
```

Clone or copy this repository to the server, then create the production env file:

```bash
cp .env.production.example .env.production
nano .env.production
```

Set real values for:

- `POSTGRES_PASSWORD`
- `OPENAI_API_KEY`
- `ACADFLIP_ADMIN_PASSWORD`
- `ACADFLIP_ADMIN_TOKEN`
- `ACADFLIP_CORS_ORIGINS`

Use long random values for passwords/tokens.

## 2. First Deploy

From the repository root:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
```

Check status:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml ps
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f backend
```

Open the app at:

```text
http://SERVER_IP/
```

The frontend calls the backend through `/api`, so browser API traffic stays on the same origin.

## 3. Migrate Existing Local File Data

If you want to move existing `.acadflip_checkpoints` and `output` data from your local machine:

1. Copy both directories to the server repository root.
2. Run the importer inside the backend container:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml exec backend \
  sh -c 'python -m acadflip_content_api.import_files_to_postgres \
    --database-url "$DATABASE_URL" \
    --checkpoint-root /app/.acadflip_checkpoints \
    --output-root /app/output'
```

For large production migrations, prefer a Postgres dump/restore instead of file import.

## 4. Backups

Create a database backup:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml exec -T postgres \
  pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" > acadflip_backup.sql
```

Restore:

```bash
cat acadflip_backup.sql | docker compose --env-file .env.production -f docker-compose.prod.yml exec -T postgres \
  psql -U "$POSTGRES_USER" "$POSTGRES_DB"
```

Also back up Docker volumes if you keep generated debug files in `backend_output`.

## 5. Updates

After pulling new code:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
```

## 6. Domain And HTTPS

For a real domain, put Caddy, nginx-proxy, Traefik, or your cloud load balancer in front of this stack.

Simple Caddy example outside this compose stack:

```text
your-domain.com {
    reverse_proxy 127.0.0.1:80
}
```

If another reverse proxy owns port 80/443, set `HTTP_PORT=8080` in `.env.production` and proxy to `127.0.0.1:8080`.

## Notes

- Do not use the default `ACADFLIP_ADMIN_PASSWORD` or `ACADFLIP_ADMIN_TOKEN` on a public server.
- The current auth is a simple single-admin bearer-token gate, suitable for private/internal v1 deployment.
- `topic + target_audience` reuse happens in the backend; use the FE regenerate checkbox to force a new job.
