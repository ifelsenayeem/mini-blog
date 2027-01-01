"""Load an EVB weighment report (.xlsx), for past months or when the live link is down.

    python -m app.import_xlsx "nov2026.xlsx"

Uses the same rules as the API, so loading a file twice, or over live data, is safe.
"""
import collections
import os
import sys
from datetime import datetime

import openpyxl

from . import store

# EVB prints finished weighments in tonnes and every other list in kg.
UNIT = {"REGULAR": "t", "CANCELED": "kg", "PENDING": "kg", "MISC": "kg"}
FIELDS = {"SR NO": "sr_no", "REG NO": "vehicle_no", "GROSS": "gross_weight", "TARE": "tare_weight", "NET WT": "net_weight",
          "IN": "in_time", "OUT": "out_time", "PRODUCT": "product", "CUSTOMER": "customer", "PAYMENT": "payment", "PMT": "payment",
          "TRANSPORT": "transporter", "DC NO": "dc_no", "DESTINATION": "destination", "AMT": "amount", "PERMIT": "permit_no"}
EXTRA = {"TR KM": "transport_km", "TR RATE": "transport_rate", "TR VALUE": "transport_value"}


def read(path: str) -> list[dict]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        kind = head = None
        for row in ws.iter_rows(values_only=True):
            first = str(row[0] or "") if row else ""
            if "WEIGHMENT REPORT FROM" in first:
                kind, head = first.split()[0], None
            elif kind in UNIT and head is None and "SR NO" in row:
                head = row
            elif head and any(v is not None for v in row):
                cells = dict(zip(head, row))
                rec = {name: cells[h] for h, name in FIELDS.items() if h in cells}
                rec = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in rec.items()}
                rec |= dict(record_type=kind, weight_unit=UNIT[kind])
                extra = {name: cells[h] for h, name in EXTRA.items() if cells.get(h)}
                out.append(rec | (dict(extra=extra) if extra else {}))
    return out


def main(path: str) -> int:
    records = read(path)
    if not records:
        print("No weighment lists found in this file")
        return 1
    results = store.save(records, "file:" + os.path.basename(path))
    print(len(records), "rows:", dict(collections.Counter(r["status"] for r in results)))
    for r in results:
        for e in r.get("errors", []):
            print(f"  rejected SR {r['sr_no']}: {e['field'] or ''} {e['message']}")
        for w in r.get("warnings", []):
            print(f"  check SR {r['sr_no']}: {w}")
    return int(any(r["status"] == "rejected" for r in results))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
