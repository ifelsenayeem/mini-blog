import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, security, store
from app.main import app

SEND, READ = "s" * 40, "r" * 40
IP = {"X-Forwarded-For": "203.0.113.7"}
R = {"X-API-Key": READ}
URL = "/api/v1/weighments"
DONE = dict(sr_no=1001, record_type="REGULAR", vehicle_no="KA01AB1234", weight_unit="t", gross_weight=60.50, tare_weight=15,
            net_weight=45.50, in_time="2026-11-30T23:21:39", out_time="2026-11-30T23:31:55", product="GSB", customer="EXAMPLE BUILDERS",
            payment="CREDIT", amount=0)
FIRST = dict(sr_no=1001, record_type="PENDING", vehicle_no="ka 01 ab-1234", weight_unit="kg", tare_weight=15000,
             in_time="2026-11-30T23:21:39", destination="SITE A")


@pytest.fixture
def api(monkeypatch):
    """A fresh, empty MySQL database for each test (see README)."""
    assert os.environ["DB_NAME"].endswith("_test"), "tests wipe the database, so its name must end in _test"
    for name, value in dict(SEND_KEYS=f"evb:{SEND}", READ_KEYS=f"website:{READ}", SEND_IPS="203.0.113.7, 198.51.100.0/24").items():
        monkeypatch.setenv(name, value)
    with db.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS weighments, weighment_history")
        for statement in Path(__file__).parents[1].joinpath("schema.sql").read_text().split(";\n")[:-1]:
            cur.execute(statement)
    security._calls.clear()
    security._used.clear()
    with TestClient(app) as c:
        yield c


_last = 0


def headers(body, secret=SEND, name="evb", stamp=None, **extra):
    global _last
    _last += 1                      # a new timestamp each time, as a sender's retry has
    stamp = str(stamp or int(time.time()) - 250 + _last % 400)
    return {"X-Sender": name, "X-Timestamp": stamp, "X-Signature": security.sign(secret, stamp, body)} | IP | extra


def raw(api, body, **kw):
    return api.post(URL, content=body, headers=headers(body, **kw))


def send(api, *records):
    return raw(api, json.dumps({"records": list(records)}).encode())


def one(api, wid="1001-20261130"):
    return api.get(f"{URL}/{wid}", headers=R).json()


def test_only_a_correctly_signed_request_is_stored(api):
    body = json.dumps({"records": [DONE]}).encode()
    good = headers(body)
    post = lambda content=body, **change: api.post(URL, content=content, headers={k: v for k, v in (good | change).items() if v}).status_code
    assert api.post(URL, content=body, headers=IP).status_code == 401                       # no signature
    assert api.post(URL, content=body, headers=IP | {"X-API-Key": SEND}).status_code == 401  # the bare secret is not enough
    assert api.post(URL, content=body, headers=IP | R).status_code == 401
    assert raw(api, body, secret=READ).status_code == 401
    assert raw(api, body, name="nobody").status_code == 401
    assert post(content=body.replace(b"45.5", b"10.4")) == 401                              # changed on the way
    assert post(**{"X-Timestamp": str(int(good["X-Timestamp"]) + 1)}) == 401
    for junk in ("", "abc", "9" * 30, "-5"):
        assert post(**{"X-Timestamp": junk}) == 401
    assert raw(api, body, stamp=int(time.time()) - 400).status_code == 401                  # too old
    assert raw(api, body, stamp=int(time.time()) + 400).status_code == 401
    assert api.get(URL, headers=R).json()["records"] == []                                  # nothing got in
    assert post() == 200
    assert post() == 409                                                                    # captured and sent again


@pytest.mark.parametrize("ip, code", [("203.0.113.7", 200), ("198.51.100.9", 200), ("203.0.113.8", 403), ("junk", 403),
                                      ("203.0.113.7, 9.9.9.9", 403), ("9.9.9.9, 203.0.113.7", 200)])
def test_only_allowed_addresses_may_send(api, ip, code):
    assert raw(api, json.dumps({"records": [DONE]}).encode(), **{"X-Forwarded-For": ip}).status_code == code


def test_reading_needs_the_read_key(api):
    for h in ({}, {"X-API-Key": SEND}, {"X-API-Key": "x"}):
        assert api.get(URL, headers=h).status_code == 401
        assert api.get(URL + "/1-20260101", headers=h).status_code == 401


def test_request_limit(api):
    codes = [api.get(URL, headers={"X-Forwarded-For": "8.8.8.8"}).status_code for _ in range(125)]
    assert codes.count(401) == 120 and codes[-1] == 429
    assert api.get(URL, headers=R).status_code == 200      # others are not affected


def test_first_weight_then_finished(api):
    assert send(api, FIRST).json()["results"][0]["status"] == "created"
    assert send(api, DONE).json()["results"][0]["status"] == "updated"
    r = one(api)
    assert (r["record_type"], r["gross_kg"], r["tare_kg"], r["net_kg"]) == ("REGULAR", 60500, 15000, 45500)
    assert r["vehicle_no"] == "KA01AB1234" and r["destination"] == "SITE A"      # left out later, so kept
    assert [h["message"]["record_type"] for h in r["history"]] == ["PENDING", "REGULAR"]


def test_retry_changes_nothing(api):
    send(api, DONE)
    assert send(api, DONE).json()["counts"]["unchanged"] == 1
    assert len(one(api)["history"]) == 1


def test_late_pending_and_cancel(api):
    send(api, DONE)
    assert send(api, FIRST).json()["results"][0]["status"] == "ignored"
    assert send(api, DONE | dict(record_type="Cancelled")).json()["results"][0]["status"] == "updated"
    assert send(api, DONE).json()["results"][0]["status"] == "ignored"
    assert one(api)["record_type"] == "CANCELED"


def test_same_number_on_another_day_is_another_truck(api):
    send(api, DONE)
    r = send(api, DONE | dict(in_time="2027-04-02T10:00:00", out_time="2027-04-02T10:30:00")).json()["results"][0]
    assert r["status"] == "created" and "SR NO also used by 1001-20261130" in r["warnings"]
    assert one(api)["in_time"].startswith("2026-11-30")


@pytest.mark.parametrize("change, word", [
    (dict(weight_unit="kg"), "really t"), (dict(gross_weight=60500), "really kg"), (dict(weight_unit=None), "weight_unit"),
    (dict(gross_weight=None), "gross_weight"), (dict(gross_weight=-1), "gross_weight"), (dict(gross_weight="NaN"), "gross_weight"),
    (dict(vehicle_no="--"), "vehicle_no"), (dict(in_time="30-11-2026 23:21"), "in_time"), (dict(in_time=1700000000), "in_time"),
    (dict(in_time="2026-13-45T00:00:00"), "in_time"), (dict(out_time="2026-11-29T00:00:00"), "before in_time"),
    (dict(record_type="OTHER"), "record_type"), (dict(sr_no="abc"), "sr_no")])
def test_bad_records_are_rejected(api, change, word):
    r = send(api, DONE | change)
    assert r.status_code == 422 and word in str(r.json()["results"][0]["errors"])


def test_one_bad_record_does_not_block_others(api):
    r = send(api, DONE | dict(sr_no=None), "junk", DONE)
    assert r.status_code == 207 and r.json()["counts"] == dict(created=1, rejected=2)


def test_bad_bodies(api):
    for body, code in ((b"{oops", 400), (b"\xff\xfe", 400), (b'{"records": [{"a": NaN}]}', 400),
                       (b'{"records": [{"a": "\\ud800"}]}', 400), (b"[" * 100_000, 400), (json.dumps([DONE]).encode(), 400), (b'{"records": []}', 400),
                       (json.dumps({"records": [DONE] * 1001}).encode(), 413), (b" " * (security.MAX_BODY + 1), 413)):
        assert raw(api, body).status_code == code


def test_warnings_and_unknown_fields(api):
    r = send(api, DONE | dict(net_weight=47.42, vehicle_no="12345", moisture=3)).json()["results"][0]
    assert len(r["warnings"]) == 3 and "net is 47420 kg" in r["warnings"][0]
    assert one(api)["extra"] == {"moisture": 3}


def test_time_zone(api):
    send(api, DONE | dict(in_time="2026-11-30T17:51:39Z", out_time="2026-11-30T18:01:55Z"))
    assert one(api)["in_time"] == "2026-11-30T23:21:39"


def test_following_changes(api):
    send(api, *[DONE | dict(sr_no=n) for n in (1, 2, 3)])
    a = api.get(URL, headers=R, params=dict(limit=2)).json()
    assert [r["sr_no"] for r in a["records"]] == [1, 2] and a["has_more"]
    b = api.get(URL, headers=R, params=dict(after_change=a["next_after_change"])).json()
    assert [r["sr_no"] for r in b["records"]] == [3] and not b["has_more"]
    send(api, DONE | dict(sr_no=1, customer="OTHER BUILDERS"))
    c = api.get(URL, headers=R, params=dict(after_change=b["next_after_change"])).json()
    assert [(r["sr_no"], r["customer"]) for r in c["records"]] == [(1, "OTHER BUILDERS")]
    assert api.get(URL, headers=R, params=dict(vehicle_no="KA01AB1234", date_from="2026-12-01")).json()["records"] == []


def test_date_filter_and_types(api):
    send(api, DONE | dict(amount=16270.500000001, customer="ರಾಮ್ & Sons", extra={"transport_km": 12}))
    row = api.get(URL, headers=R, params=dict(date_from="2026-11-30", date_to="2026-11-30")).json()["records"][0]
    assert (float(row["amount"]), row["customer"], row["extra"]) == (16270.5, "ರಾಮ್ & Sons", {"transport_km": 12})
    assert api.get(URL, headers=R, params=dict(date_to="2026-11-29")).json()["records"] == []


def test_text_is_never_run_as_sql(api):
    nasty = "'); DROP TABLE weighments; --"
    send(api, DONE | dict(customer=nasty))
    assert one(api)["customer"] == nasty
    assert api.get(URL, headers=R, params=dict(vehicle_no="' OR 1=1 -- ")).json()["records"] == []


def test_nothing_is_half_saved(api, monkeypatch):
    real, calls = store.save_one, []
    def fail_on_second(*a):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("database went away")
        return real(*a)
    monkeypatch.setattr(store, "save_one", fail_on_second)
    with pytest.raises(RuntimeError):
        send(api, DONE, DONE | dict(sr_no=2))
    assert api.get(URL, headers=R).json()["records"] == []


@pytest.mark.parametrize("change", [dict(SEND_KEYS="evb:short"), dict(SEND_KEYS=""), dict(SEND_IPS=""), dict(SEND_IPS="abc"),
                                    dict(READ_KEYS=f"website:{SEND}")])
def test_unsafe_settings_stop_startup(monkeypatch, change):
    for k, v in (dict(SEND_KEYS=f"evb:{SEND}", READ_KEYS=f"website:{READ}", SEND_IPS="203.0.113.7") | change).items():
        monkeypatch.setenv(k, v)
    with pytest.raises((RuntimeError, ValueError)):
        security.check_settings()
