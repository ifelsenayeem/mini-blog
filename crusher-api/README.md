# Crusher weighbridge API

Receives weighments from the EVB weighbridge software, stores them in MySQL, and serves them to the dispatch website.

    EVB  --signed POST-->  API  -->  MySQL
                            ^
                            +--read key--  dispatch website

Python, FastAPI and MySQL. How EVB sends data is in [EVB_API_GUIDE.md](EVB_API_GUIDE.md).

| File | What it does |
|---|---|
| `schema.sql` | the two tables |
| `app/main.py` | the web addresses |
| `app/security.py` | who may send and read |
| `app/models.py` | the fields, and the checks on them |
| `app/store.py` | saving and reading |
| `app/db.py` | the MySQL connection |
| `app/import_xlsx.py` | loads an EVB Excel report |

## Install (Ubuntu with Docker)

```sh
cd /opt/crusher-api
cp .env.example .env && chmod 600 .env
nano .env                                  # fill in every PASTE_; make secrets with: openssl rand -hex 32
docker compose up -d --build
curl http://127.0.0.1:8100/healthz         # {"ok":true}
```

Then point a sub-domain at the server, add the block in `Caddyfile.example` to `/etc/caddy/Caddyfile`, and run
`sudo systemctl reload caddy`. After changing `.env`, run `docker compose up -d --force-recreate api`.

## The database

- `weighments`: one row per ticket, as it stands now.
- `weighment_history`: every message that changed a ticket, exactly as it was sent.

```sh
# look inside
docker compose exec db sh -c 'mysql -u$MYSQL_USER -p$MYSQL_PASSWORD $MYSQL_DATABASE'
# back up
docker compose exec -T db sh -c 'mysqldump --single-transaction --no-tablespaces -u$MYSQL_USER -p$MYSQL_PASSWORD $MYSQL_DATABASE' > backup.sql
# restore
docker compose exec -T db sh -c 'mysql -u$MYSQL_USER -p$MYSQL_PASSWORD $MYSQL_DATABASE' < backup.sql
```

`docker compose down` keeps the data. **`docker compose down -v` deletes it.**

Load past months from an EVB Excel report (safe to run twice):

```sh
docker compose cp nov2026.xlsx api:/tmp/nov.xlsx
docker compose exec api python -m app.import_xlsx /tmp/nov.xlsx
```

## Reading

    GET http://127.0.0.1:8100/api/v1/weighments?after_change=0&limit=100      header X-API-Key: <read key>

Keep `next_after_change` from the reply and send it as `after_change` next time: you get only new and changed tickets.
Filters: `sr_no`, `vehicle_no`, `customer`, `record_type`, `date_from`, `date_to`.
`GET /api/v1/weighments/1001-20261130` gives one ticket with its history.

## Security

A sending request must come from an address in `SEND_IPS`, be signed with the sender's secret within the last 5 minutes,
and not have been used before. Each address may make 120 requests a minute. Reading isn't possible from the internet:
Caddy lets only the sending call through, and MySQL has no open port. If a secret leaks, replace it in `.env` and recreate
the container. Don't put another proxy, such as Cloudflare, in front of Caddy: every sender would be refused.

## Tests

They need a MySQL database whose name ends in `_test`, because they wipe it:

```sh
docker run -d --name testdb -p 3307:3306 -e MYSQL_ROOT_PASSWORD=pw -e MYSQL_DATABASE=crusher_test mysql:8.4
pip install -r requirements-dev.txt
DB_PORT=3307 DB_USER=root DB_PASSWORD=pw DB_NAME=crusher_test python -m pytest
```
