"""Publish an approved wake plan so the ESP32 clock can read it.

This is the only place the agent touches the physical world, and it is one
HTTP POST of a small record. The clock polls; nothing is pushed into the
bedroom. Standard library only, so it adds no dependency to the deployed app.

Keys: SUPABASE_URL and SUPABASE_SERVICE_KEY come from Streamlit secrets or the
environment. The service key WRITES and must stay server-side. The device gets
the anon key, which the table's row-level policy allows only to read.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta

TABLE = os.environ.get("SUPABASE_TABLE", "wake_plans")
VALID_FOR = timedelta(hours=10)        # rule 3: records go stale on purpose


def _creds() -> tuple[str, str] | None:
    url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")
    return (url, key) if url and key else None


def publish_plan(plan: dict, trip, device_id: str, *, allow_later: bool,
                 approved_by: str = "human") -> dict:
    """Write one approved record. Returns {"ok": bool, ...}.

    `allow_later` is the physical half of the human gate: the firmware applies
    an earlier wake time on its own, but will not move the alarm LATER unless
    this flag says a person approved that specific change.
    """
    creds = _creds()
    if not creds:
        return {"ok": False, "error": "Supabase is not configured on this deployment"}
    url, key = creds

    now = datetime.now()
    record = {
        "device_id": device_id,
        "wake_at": plan["wake_time"].strftime("%Y-%m-%dT%H:%M:%S"),
        "depart_at": plan["depart_time"].strftime("%Y-%m-%dT%H:%M:%S"),
        "fallback_wake_at": (plan["wake_time"] - timedelta(minutes=20)
                             ).strftime("%Y-%m-%dT%H:%M:%S"),
        "expires_at": (now + VALID_FOR).strftime("%Y-%m-%dT%H:%M:%S"),
        "allow_later": bool(allow_later),
        "approved_by": approved_by,
        "reason": (f"travel {plan['travel_min_used']:.0f} min + "
                   f"{plan['buffer_min']} min buffer ({plan['data_quality']}); "
                   f"arrive by {trip.arrive_by:%H:%M}")[:280],
    }

    req = urllib.request.Request(
        f"{url}/rest/v1/{TABLE}",
        data=json.dumps(record).encode(),
        headers={"apikey": key, "Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "Prefer": "return=minimal"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            if r.status in (200, 201, 204):
                return {"ok": True, "record": record}
            return {"ok": False, "error": f"Supabase returned {r.status}",
                    "record": record}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"HTTP {exc.code}: {exc.read()[:200].decode()}"}
    except Exception as exc:                       # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def configured() -> bool:
    return _creds() is not None
