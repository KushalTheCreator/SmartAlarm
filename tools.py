"""WakeAlert tools -- every external call the agents can make.

A tool always returns a dict carrying `ok` and `source`. Nothing is invented
here: a failed call says so and the agent decides what to do about it.

Free data sources (no payment, no billing account):
  * Nominatim (OpenStreetMap)  -- geocoding, no key
  * OSRM public server         -- free-flow driving time, no key
  * Open-Meteo                 -- hourly forecast, no key
  * TomTom Routing             -- traffic-aware time for a FUTURE departure (free key)
  * Georgia 511                -- live GDOT incidents (free key, optional)

Public-deployment safety: MAX_CALLS_PER_RUN caps how many HTTP calls one
planning run may make, whoever is driving the UI.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime

UA = "WakeAlert-CIS4394-student-project"
TIMEOUT = 20
MAX_CALLS_PER_RUN = 12
CALL_LOG: list[dict] = []


class ToolBudgetExceeded(RuntimeError):
    """Raised when one run tries to exceed MAX_CALLS_PER_RUN."""


def reset_budget() -> None:
    CALL_LOG.clear()


def _get(url: str, params: dict | None = None) -> dict:
    if len(CALL_LOG) >= MAX_CALLS_PER_RUN:
        raise ToolBudgetExceeded(
            f"tool-call budget of {MAX_CALLS_PER_RUN} per run is spent")
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    entry = {"url": full.split("?")[0], "at": datetime.now().isoformat(timespec="seconds")}
    try:
        req = urllib.request.Request(full, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            data = json.loads(r.read().decode("utf-8"))
        entry["status"] = "ok"
        CALL_LOG.append(entry)
        return {"ok": True, "data": data}
    except Exception as exc:                       # noqa: BLE001
        entry["status"] = f"failed: {type(exc).__name__}"
        CALL_LOG.append(entry)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------- geocoding
def geocode(place: str) -> dict:
    """Address or place name -> coordinates.

    Nominatim is strict about house numbers, so a failed lookup is retried with
    the street number dropped; the label says what actually matched.
    """
    attempts = [place.strip().strip(",")]
    without_number = re.sub(r"^\s*\d+\s+", "", attempts[0])
    if without_number != attempts[0]:
        attempts.append(without_number)

    for i, query in enumerate(attempts):
        r = _get("https://nominatim.openstreetmap.org/search",
                 {"q": query, "format": "json", "limit": 1})
        if r["ok"] and r["data"]:
            hit = r["data"][0]
            return {"ok": True, "source": "nominatim",
                    "lat": float(hit["lat"]), "lon": float(hit["lon"]),
                    "label": hit.get("display_name", query),
                    "exact": i == 0, "matched_query": query}
    return {"ok": False, "source": "nominatim",
            "error": f"no match for {place!r} (also tried without the street number)"}


def geocode_candidates(place: str, limit: int = 3) -> dict:
    """Up to `limit` matches, so the Intake agent can ask which one is meant.

    Nominatim is strict about house numbers, so a failed lookup is retried with
    the street number dropped.
    """
    attempts = [place.strip().strip(",")]
    without_number = re.sub(r"^\s*\d+\s+", "", attempts[0])
    if without_number != attempts[0]:
        attempts.append(without_number)

    for i, query in enumerate(attempts):
        r = _get("https://nominatim.openstreetmap.org/search",
                 {"q": query, "format": "json", "limit": max(1, min(limit, 5))})
        if r["ok"] and r["data"]:
            hits = [{"label": h.get("display_name", query),
                     "lat": float(h["lat"]), "lon": float(h["lon"])}
                    for h in r["data"]]
            return {"ok": True, "source": "nominatim", "candidates": hits,
                    "exact": i == 0, "matched_query": query}
    return {"ok": False, "source": "nominatim",
            "error": f"no match for {place!r} (also tried without the street number)"}


# ---------------------------------------------------------------- weather
def weather(lat: float, lon: float, when: datetime) -> dict:
    r = _get("https://api.open-meteo.com/v1/forecast",
             {"latitude": round(lat, 4), "longitude": round(lon, 4),
              "hourly": "precipitation,wind_speed_10m,visibility",
              "forecast_days": 3, "timezone": "America/New_York"})
    if not r["ok"]:
        return {"ok": False, "source": "open-meteo", "error": r["error"]}
    h = r["data"]["hourly"]
    stamp = when.strftime("%Y-%m-%dT%H:00")
    if stamp not in h["time"]:
        return {"ok": False, "source": "open-meteo", "error": f"no forecast for {stamp}"}
    i = h["time"].index(stamp)
    return {"ok": True, "source": "open-meteo", "hour": stamp,
            "precip_mm": h["precipitation"][i] or 0.0,
            "wind_kmh": h["wind_speed_10m"][i],
            "visibility_m": (h.get("visibility") or [None])[i]}


# ---------------------------------------------------------------- routing
# Weekday congestion multipliers applied to free-flow time when no traffic key
# is configured. A MODEL, never presented as observed data.
CONGESTION = {0: 1.00, 1: 1.00, 2: 1.00, 3: 1.00, 4: 1.02, 5: 1.10, 6: 1.30,
              7: 1.55, 8: 1.60, 9: 1.35, 10: 1.15, 11: 1.15, 12: 1.20, 13: 1.15,
              14: 1.20, 15: 1.40, 16: 1.55, 17: 1.60, 18: 1.45, 19: 1.20,
              20: 1.10, 21: 1.05, 22: 1.00, 23: 1.00}


def route_free_flow(o: tuple[float, float], d: tuple[float, float]) -> dict:
    url = (f"https://router.project-osrm.org/route/v1/driving/"
           f"{o[1]},{o[0]};{d[1]},{d[0]}")
    r = _get(url, {"overview": "false"})
    if not r["ok"]:
        return {"ok": False, "source": "osrm", "error": r["error"]}
    if r["data"].get("code") != "Ok" or not r["data"].get("routes"):
        return {"ok": False, "source": "osrm", "error": r["data"].get("code", "no route")}
    leg = r["data"]["routes"][0]
    return {"ok": True, "source": "osrm", "free_flow_min": leg["duration"] / 60.0,
            "distance_km": leg["distance"] / 1000.0}


def route_with_traffic(o: tuple[float, float], d: tuple[float, float],
                       depart_at: datetime, free_flow_min: float | None = None) -> dict:
    """Travel time for a FUTURE departure (TomTom), or the documented model."""
    key = os.environ.get("TOMTOM_API_KEY", "").strip()
    if key:
        url = (f"https://api.tomtom.com/routing/1/calculateRoute/"
               f"{o[0]},{o[1]}:{d[0]},{d[1]}/json")
        r = _get(url, {"key": key, "traffic": "true", "computeTravelTimeFor": "all",
                       "departAt": depart_at.strftime("%Y-%m-%dT%H:%M:%S")})
        if r["ok"] and r["data"].get("routes"):
            s = r["data"]["routes"][0]["summary"]
            return {"ok": True, "source": "tomtom", "quality": "live_traffic",
                    "depart_at": depart_at.isoformat(timespec="minutes"),
                    "travel_min": s["travelTimeInSeconds"] / 60.0,
                    "delay_min": s.get("trafficDelayInSeconds", 0) / 60.0,
                    "distance_km": s["lengthInMeters"] / 1000.0}
        fallback_reason = r.get("error") or "tomtom returned no route"
    else:
        fallback_reason = "no TOMTOM_API_KEY set"

    if free_flow_min is None:
        ff = route_free_flow(o, d)
        if not ff["ok"]:
            return {"ok": False, "source": "none", "error": ff["error"]}
        free_flow_min = ff["free_flow_min"]
    factor = CONGESTION[depart_at.hour] if depart_at.weekday() < 5 else 1.0 + (
        CONGESTION[depart_at.hour] - 1.0) * 0.4
    return {"ok": True, "source": "osrm+congestion-model", "quality": "modeled",
            "fallback_reason": fallback_reason,
            "depart_at": depart_at.isoformat(timespec="minutes"),
            "travel_min": free_flow_min * factor,
            "delay_min": free_flow_min * (factor - 1.0),
            "model_factor": factor}


# ---------------------------------------------------------------- incidents
def incidents(lat: float, lon: float, radius_km: float = 15.0) -> dict:
    key = os.environ.get("GA511_API_KEY", "").strip()
    if not key:
        return {"ok": False, "source": "511ga", "error": "no GA511_API_KEY set"}
    r = _get("https://511ga.org/api/v2/get/event", {"key": key, "format": "json"})
    if not r["ok"]:
        return {"ok": False, "source": "511ga", "error": r["error"]}
    near = []
    for e in r["data"] if isinstance(r["data"], list) else []:
        try:
            dlat = float(e["Latitude"]) - lat
            dlon = float(e["Longitude"]) - lon
            if (dlat * 111) ** 2 + (dlon * 93) ** 2 <= radius_km ** 2:
                near.append({"type": e.get("EventType"), "road": e.get("RoadwayName"),
                             "desc": (e.get("Description") or "")[:140]})
        except (KeyError, TypeError, ValueError):
            continue
    return {"ok": True, "source": "511ga", "count": len(near), "events": near[:5]}
