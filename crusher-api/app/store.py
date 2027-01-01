"""Saving and reading weighments.

- Sending the same record again changes nothing, so a sender can always retry.
- PENDING becomes REGULAR, MISC or CANCELED. CANCELED is final, and a late PENDING never undoes a finished ticket.
- A field that is left out keeps its stored value; a field sent as null or "" is cleared.
"""
import json
import re
from datetime import datetime, timedelta

from pydantic import ValidationError

from . import db
from .models import IST, Weighment

VEHICLE = re.compile(r"[A-Z]{2}\d{1,2}[A-Z]{0,3}\d{4}|\d{2}BH\d{4}[A-Z]{1,2}")
NET_TOLERANCE_KG = 20


def save(records: list, sender: str) -> list[dict]:
    """Save each record on its own merits; one bad record never blocks the others."""
    results = []
    with db.cursor() as cur:
        # One sender at a time. This keeps updates to a ticket in order, and change_no in order for readers.
        cur.execute("SELECT GET_LOCK('save_weighments', 30) AS got")
        if not cur.fetchone()["got"]:
            raise TimeoutError("another sender is still saving")
        for index, message in enumerate(records):
            try:
                w = Weighment.model_validate(message)
            except ValidationError as e:
                sr_no = message.get("sr_no") if isinstance(message, dict) else None
                results.append(dict(index=index, sr_no=sr_no, status="rejected", errors=explain(e)))
            else:
                results.append(dict(index=index, sr_no=w.sr_no, id=w.id) | save_one(cur, w, message, sender))
    return results


def save_one(cur, w: Weighment, message: dict, sender: str) -> dict:
    now = datetime.now(IST).replace(tzinfo=None, microsecond=0)
    cur.execute("SELECT * FROM weighments WHERE id = %s", w.id)
    old = decode(cur.fetchone())

    if old and old["record_type"] != w.record_type and (old["record_type"] == "CANCELED" or w.record_type == "PENDING"):
        return dict(status="ignored", reason=f"already {old['record_type']}, {w.record_type} not applied")

    new = (old or dict(id=w.id, created_at=now, extra={})) | w.columns()
    new["extra"] = new["extra"] | w.extra | (w.model_extra or {})
    new["warnings"] = find_warnings(cur, w, new, now)
    if new == old:
        return dict(status="unchanged", warnings=new["warnings"])

    cur.execute("INSERT INTO weighment_history (weighment_id, sender, received_at, message) VALUES (%s, %s, %s, %s)",
                (w.id, sender, now, json.dumps(message)))
    new |= dict(change_no=cur.lastrowid, updated_at=now)
    row = new | dict(extra=json.dumps(new["extra"]), warnings=json.dumps(new["warnings"]))
    columns = ", ".join(row)
    values = ", ".join(["%s"] * len(row))
    updates = ", ".join(f"{c} = new.{c}" for c in row)
    cur.execute(f"INSERT INTO weighments ({columns}) VALUES ({values}) AS new ON DUPLICATE KEY UPDATE {updates}",
                list(row.values()))
    return dict(status="updated" if old else "created", warnings=new["warnings"])


def find_warnings(cur, w: Weighment, row: dict, now: datetime) -> list[str]:
    """Things that are odd but possible. The record is still saved."""
    found = []
    gross, tare, net = (row.get(c) for c in ("gross_kg", "tare_kg", "net_kg"))
    if None not in (gross, tare, net):
        if abs(abs(gross - tare) - net) > NET_TOLERANCE_KG:
            found.append(f"gross and tare differ by {abs(gross - tare)} kg but net is {net} kg")
        if gross < tare:
            found.append("gross is less than tare")
    if not VEHICLE.fullmatch(w.vehicle_no):
        found.append(f"{w.vehicle_no} does not look like a registration number")
    if (row.get("out_time") or w.in_time) > now + timedelta(minutes=10):
        found.append("the time is in the future; check the weighbridge PC clock")
    if w.model_extra:
        found.append("unknown fields kept under extra: " + ", ".join(sorted(w.model_extra)))
    cur.execute("SELECT id FROM weighments WHERE sr_no = %s AND id < %s LIMIT 1", (w.sr_no, w.id))
    if other := cur.fetchone():
        found.append(f"SR NO also used by {other['id']}")
    return found


def explain(error: ValidationError) -> list[dict]:
    return [dict(field=".".join(map(str, e["loc"])) or None, message=e["msg"].removeprefix("Value error, "))
            for e in error.errors()]


def decode(row: dict | None) -> dict | None:
    """MySQL returns JSON columns as text."""
    return row and row | {c: json.loads(row[c]) for c in ("extra", "warnings", "message") if c in row}


def find(after_change=0, limit=100, sr_no=None, vehicle_no=None, customer=None, record_type=None,
         date_from=None, date_to=None) -> dict:
    filters = {"change_no > %s": after_change, "sr_no = %s": sr_no, "vehicle_no = %s": vehicle_no, "customer = %s": customer,
               "record_type = %s": record_type, "in_time >= %s": date_from,
               "in_time < %s": date_to and date_to + timedelta(days=1)}
    filters = {sql: value for sql, value in filters.items() if value is not None}
    with db.cursor() as cur:
        cur.execute(f"SELECT * FROM weighments WHERE {' AND '.join(filters)} ORDER BY change_no LIMIT %s",
                    [*filters.values(), limit + 1])
        rows = [decode(r) for r in cur.fetchall()]
    page = rows[:limit]
    return dict(records=page, has_more=len(rows) > limit,
                next_after_change=page[-1]["change_no"] if page else after_change)


def get(weighment_id: str) -> dict | None:
    """One ticket with every message that changed it."""
    with db.cursor() as cur:
        cur.execute("SELECT * FROM weighments WHERE id = %s", weighment_id)
        row = decode(cur.fetchone())
        if row:
            cur.execute("SELECT * FROM weighment_history WHERE weighment_id = %s ORDER BY change_no", weighment_id)
            row["history"] = [decode(h) for h in cur.fetchall()]
    return row
