"""Weighbridge API: receives weighments from EVB and serves them to the dispatch website."""
import json
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import db, security, store

MAX_RECORDS = 1000


@asynccontextmanager
async def lifespan(app):
    security.check_settings()
    yield


app = FastAPI(lifespan=lifespan, openapi_url=None)   # no public documentation page
api = "/api/v1/weighments"
limited = [Depends(security.limit)]


@app.post(api, dependencies=limited)
async def send(request: Annotated[tuple[str, bytes], Depends(security.signed)]):
    sender, body = request
    records = read_records(body)
    results = await run_in_threadpool(store.save, records, sender)
    counts = Counter(r["status"] for r in results)
    status = 200 if not counts["rejected"] else 422 if counts["rejected"] == len(results) else 207
    return JSONResponse(dict(counts=counts, results=results), status)


@app.get(api, dependencies=limited + [Depends(security.reader)])
def find(after_change: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=1000)] = 100,
         sr_no: int | None = None, vehicle_no: str | None = None, customer: str | None = None,
         record_type: Literal["PENDING", "REGULAR", "MISC", "CANCELED"] | None = None,
         date_from: date | None = None, date_to: date | None = None):
    return store.find(after_change, limit, sr_no, vehicle_no, customer, record_type, date_from, date_to)


@app.get(api + "/{weighment_id}", dependencies=limited + [Depends(security.reader)])
def get(weighment_id: str):
    row = store.get(weighment_id)
    if not row:
        raise HTTPException(404, "No such weighment")
    return row


@app.get("/healthz")
def health():
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM weighments LIMIT 1")
    return dict(ok=True)


def read_records(body: bytes) -> list:
    def refuse(value):
        raise ValueError(f"{value} is not a JSON number")
    try:
        data = json.loads(body, parse_constant=refuse)
        json.dumps(data, ensure_ascii=False).encode()   # fails on broken characters, which MySQL can't store
    except (ValueError, RecursionError):
        raise HTTPException(400, "Body is not valid JSON")
    records = data.get("records") if isinstance(data, dict) else None
    if not isinstance(records, list) or not records:
        raise HTTPException(400, 'Body must be {"records": [ ... ]} with at least one record')
    if len(records) > MAX_RECORDS:
        raise HTTPException(413, f"At most {MAX_RECORDS} records at a time")
    return records
