"""HERE Traffic API v7 adapter. Credentials stay server-side; responses are normalized."""
from datetime import datetime, timezone
import json
import math
import os
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://data.traffic.hereapi.com/v7"
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 5_000_000
CACHE_TTL_SECONDS = 60
MIN_REQUEST_INTERVAL_SECONDS = 5
_cache = {}
_cache_lock = threading.Lock()
_last_request_at = 0.0


class TrafficNotConfigured(Exception):
    pass


class TrafficProviderError(Exception):
    pass


class TrafficRateLimited(Exception):
    pass


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _shape_points(location):
    shape = location.get("shape") if isinstance(location, dict) else None
    links = shape.get("links", []) if isinstance(shape, dict) else []
    points = []
    for link in links if isinstance(links, list) else []:
        for point in link.get("points", []) if isinstance(link, dict) else []:
            if not isinstance(point, dict):
                continue
            lat, lon = point.get("lat"), point.get("lng", point.get("lon"))
            if _number(lat) and _number(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
                pair = [round(float(lat), 6), round(float(lon), 6)]
                if not points or pair != points[-1]:
                    points.append(pair)
    return points


def _description(value, fallback):
    if isinstance(value, dict):
        value = value.get("value")
    return str(value)[:240] if value else fallback


def normalize_flow(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
        raise TrafficProviderError("HERE returned an unexpected flow response.")
    items = []
    for index, item in enumerate(payload.get("results", [])[:1000]):
        if not isinstance(item, dict):
            continue
        current = item.get("currentFlow") or {}
        if not isinstance(current, dict):
            continue
        speed = current.get("speed")
        free_flow = current.get("freeFlow")
        jam = current.get("jamFactor")
        confidence = current.get("confidence")
        items.append({
            "id": f"flow-{index}",
            "name": _description((item.get("location") or {}).get("description"), "Road segment"),
            "geometry": _shape_points(item.get("location") or {}),
            "speed_kmph": round(speed * 3.6, 1) if _number(speed) else None,
            "free_flow_speed_kmph": round(free_flow * 3.6, 1) if _number(free_flow) else None,
            "jam_factor": round(float(jam), 2) if _number(jam) else None,
            "confidence": round(float(confidence), 2) if _number(confidence) else None,
            "traversability": str(current.get("traversability") or "unknown"),
            "jam_tendency": current.get("jamTendency", 0),
        })
    return items


def normalize_incidents(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
        raise TrafficProviderError("HERE returned an unexpected incidents response.")
    items = []
    for index, item in enumerate(payload.get("results", [])[:1000]):
        if not isinstance(item, dict):
            continue
        details = item.get("incidentDetails") or {}
        if not isinstance(details, dict):
            details = {}
        items.append({
            "id": f"incident-{index}",
            "name": _description((item.get("location") or {}).get("description"), "Road incident"),
            "description": _description(details.get("description"), "Incident details not provided"),
            "type": str(details.get("type") or "unknown"),
            "severity": str(details.get("severity") or "unknown"),
            "start_time": details.get("startTime"),
            "end_time": details.get("endTime"),
            "geometry": _shape_points(item.get("location") or {}),
        })
    return items


def _request(endpoint, params, api_key):
    query = urlencode({**params, "apiKey": api_key})
    request = Request(
        f"{BASE_URL}/{endpoint}?{query}",
        headers={"Accept": "application/json", "User-Agent": "FlowSight/1.0"},
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise TrafficProviderError("HERE returned too much data for this area.")
        return json.loads(raw)
    except HTTPError as error:
        if error.code in (401, 403):
            raise TrafficProviderError("HERE rejected the API key or this API is not enabled for the account.") from error
        if error.code == 429:
            raise TrafficProviderError("HERE rate limit reached. Wait before refreshing traffic again.") from error
        raise TrafficProviderError(f"HERE Traffic API returned HTTP {error.code}.") from error
    except (URLError, TimeoutError, OSError) as error:
        raise TrafficProviderError("HERE Traffic API is temporarily unreachable.") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise TrafficProviderError("HERE returned invalid JSON.") from error


def traffic_snapshot(payload):
    global _last_request_at
    api_key = os.environ.get("HERE_API_KEY", "").strip()
    if not api_key:
        raise TrafficNotConfigured("Live traffic is not configured. Add HERE_API_KEY to the backend environment.")
    if not isinstance(payload, dict):
        raise ValueError("Send a JSON object with lat, lon and optional radius_m.")
    lat, lon = payload.get("lat"), payload.get("lon")
    if not _number(lat) or not _number(lon) or not 6 <= lat <= 37.5 or not 68 <= lon <= 98:
        raise ValueError("Choose a valid point in the India-focused map area.")
    radius = payload.get("radius_m", 1500)
    if isinstance(radius, bool) or not isinstance(radius, int) or not 500 <= radius <= 5000:
        raise ValueError("radius_m must be a whole number between 500 and 5000.")
    lat, lon = round(float(lat), 5), round(float(lon), 5)
    key = (lat, lon, radius)
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < CACHE_TTL_SECONDS:
            return {**cached[1], "cached": True}
        if now - _last_request_at < MIN_REQUEST_INTERVAL_SECONDS:
            raise TrafficRateLimited("Please wait a few seconds before requesting another traffic area.")
        _last_request_at = now
    area = f"circle:{lat},{lon};r={radius}"
    params = {"in": area, "locationReferencing": "shape"}
    flow_payload = _request("flow", params, api_key)
    incidents_payload = _request("incidents", params, api_key)
    flow = normalize_flow(flow_payload)
    incidents = normalize_incidents(incidents_payload)
    result = {
        "provider": "HERE Traffic API v7",
        "city_context": "Nagpur, Maharashtra, India" if abs(lat - 21.1458) < 0.5 and abs(lon - 79.0882) < 0.5 else "Selected India map area",
        "center": {"lat": lat, "lon": lon},
        "radius_m": radius,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source_updated": flow_payload.get("sourceUpdated"),
        "flow": flow,
        "incidents": incidents,
        "flow_count": len(flow),
        "incident_count": len(incidents),
        "cached": False,
        "data_note": "Provider-reported traffic flow and incidents. Coverage varies by road; confidence indicates whether speed is based on real-time probe data or historical/speed-limit data.",
    }
    with _cache_lock:
        _cache[key] = (now, result)
        for old_key, (created, _) in list(_cache.items()):
            if now - created >= CACHE_TTL_SECONDS:
                _cache.pop(old_key, None)
    return result
