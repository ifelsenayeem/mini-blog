"""Who may call the API.

Sending needs all of these:
  1. the request comes from an address in SEND_IPS
  2. it is signed with the sender's secret; the secret itself is never sent
  3. it was signed in the last 5 minutes, and that signature was not used before
Reading needs a read key. Everyone is limited to PER_MINUTE requests a minute.
"""
import hashlib
import hmac
import ipaddress
import os
import threading
import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader

MAX_BODY = 5 * 1024 * 1024
MAX_AGE = 300
PER_MINUTE = 120


def keys(var: str) -> dict[str, str]:
    """SEND_KEYS="evb:<secret>,backup:<secret>" -> {name: secret}"""
    out = {}
    for pair in filter(None, (p.strip() for p in os.environ.get(var, "").split(","))):
        name, _, key = pair.partition(":")
        if not name or len(key) < 32:
            raise RuntimeError(f"{var}: each entry is name:key with a key of at least 32 characters")
        out[name] = key
    return out


def send_ips() -> list | None:
    """Allowed networks, or None for SEND_IPS=any."""
    raw = os.environ.get("SEND_IPS", "").strip()
    if raw.lower() == "any":
        return None
    nets = [ipaddress.ip_network(p.strip()) for p in raw.split(",") if p.strip()]
    if not nets:
        raise RuntimeError('SEND_IPS must list the addresses that may send (or "any" while testing)')
    return nets


def check_settings() -> None:
    send, read = keys("SEND_KEYS"), keys("READ_KEYS")
    if not send or not read:
        raise RuntimeError("Set SEND_KEYS and READ_KEYS (see .env.example)")
    if set(send.values()) & set(read.values()):
        raise RuntimeError("SEND_KEYS and READ_KEYS must not share a key")
    if send_ips() is None:
        print("WARNING: SEND_IPS=any - signed requests are accepted from every address")


def client_ip(request: Request) -> str:
    """Only Caddy can reach this port, and Caddy puts the caller's real address last in X-Forwarded-For."""
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[-1].strip() or (request.client.host if request.client else "")


_lock = threading.Lock()
_calls: dict[str, tuple[int, int]] = {}   # address -> (minute, count)
_used: dict[str, float] = {}              # signature -> when it can be forgotten


def limit(request: Request) -> None:
    ip, minute = client_ip(request), int(time.time() // 60)
    with _lock:
        if len(_calls) > 10_000:
            for k in [k for k, (m, _) in _calls.items() if m != minute]:
                del _calls[k]
        m, n = _calls.get(ip, (minute, 0))
        n = n + 1 if m == minute else 1
        _calls[ip] = (minute, n)
    if n > PER_MINUTE:
        raise HTTPException(429, "Too many requests; try again in a minute", {"Retry-After": "60"})


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


async def signed(request: Request) -> tuple[str, bytes]:
    """Check a sending request. Returns the sender's name and the body."""
    nets = send_ips()
    if nets is not None:
        try:
            known = any(ipaddress.ip_address(client_ip(request)) in n for n in nets)
        except ValueError:
            known = False
        if not known:
            raise HTTPException(403, "This address may not send")

    refused = HTTPException(401, "Missing or wrong signature")
    name, stamp = request.headers.get("x-sender", ""), request.headers.get("x-timestamp", "")
    given = request.headers.get("x-signature", "").lower()
    secret = keys("SEND_KEYS").get(name)
    if not secret or not given or not (stamp.isascii() and stamp.isdigit() and len(stamp) <= 12):
        raise refused
    now = time.time()
    if abs(now - int(stamp)) > MAX_AGE:
        raise HTTPException(401, "X-Timestamp is more than 5 minutes off; check the sending computer's clock")

    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise HTTPException(413, "Body is larger than 5 MB; send fewer records")
    body = bytes(body)
    if not hmac.compare_digest(sign(secret, stamp, body).encode(), given.encode()):
        raise refused
    with _lock:
        for k in [k for k, until in _used.items() if until < now]:
            del _used[k]
        if given in _used:
            raise HTTPException(409, "This exact request was already received; to retry, sign it again with a new X-Timestamp")
        _used[given] = int(stamp) + MAX_AGE + 1
    return name, body


_read_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def reader(key: Annotated[str | None, Depends(_read_key)]) -> str:
    for name, good in keys("READ_KEYS").items():
        if hmac.compare_digest((key or "").encode(), good.encode()):
            return name
    raise HTTPException(401, "Missing or wrong X-API-Key")
