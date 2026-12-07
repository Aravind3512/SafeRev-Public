"""Explicit bounded public projection I/O; never opens a research or operational DB."""

import base64
import json
import re
from pathlib import Path

import httpx

from saferev.bounded_http import read_response
from saferev.operations.contracts import PublicSnapshot
from saferev.research_model import parse_json

MAX_PUBLIC_BYTES = 2_000_000


def decode_snapshot(raw: bytes) -> PublicSnapshot:
    if len(raw) > MAX_PUBLIC_BYTES:
        raise ValueError("Public projection exceeds configured bound")
    return PublicSnapshot.model_validate(parse_json(raw.decode()))


def read_snapshot(path: Path) -> PublicSnapshot:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PUBLIC_BYTES:
        raise ValueError("Missing, symlinked or oversized public projection")
    with path.open("rb") as handle:
        return decode_snapshot(handle.read(MAX_PUBLIC_BYTES + 1))


def write_snapshot(snapshot: PublicSnapshot, path: Path) -> None:
    snapshot = PublicSnapshot.model_validate(snapshot)
    raw = snapshot.model_dump_json(indent=2).encode()
    decode_snapshot(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(raw)


def read_supabase_snapshot(
    url: str, key: str, *, client: httpx.Client | None = None
) -> PublicSnapshot:
    """GET only, fixed public relation, publishable/anon key only; no service role."""
    if not re.fullmatch(r"https://[a-z0-9]{10,40}\.supabase\.co", url):
        raise ValueError("Expected a canonical Supabase project URL")
    if key.startswith("sb_publishable_"):
        pass
    elif key.count(".") == 2:
        try:
            encoded = key.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        except (ValueError, UnicodeError) as error:
            raise ValueError("Invalid public API key") from error
        if not isinstance(claims, dict) or claims.get("role") != "anon":
            raise ValueError("Public application refuses service-role credentials")
    else:
        raise ValueError("Public application requires a publishable or anon key")
    owned = client is None
    active = client or httpx.Client(trust_env=False, follow_redirects=False, timeout=10)
    try:
        headers = {"apikey": key}
        if key.count(".") == 2:
            headers["Authorization"] = "Bearer " + key
        raw = read_response(
            active,
            "GET",
            url + "/rest/v1/saferev_public",
            params={"id": "eq.current", "select": "payload"},
            headers=headers,
            max_bytes=MAX_PUBLIC_BYTES,
            timeout=10,
        )
        value = parse_json(raw.decode())
        if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
            raise ValueError("One published snapshot is required")
        return PublicSnapshot.model_validate(value[0]["payload"])
    finally:
        if owned:
            active.close()
