"""
AeroPulse HTTP Server & Air Quality Telemetry API.

Serves static dashboard assets and provides REST endpoints for:
- /api/health
- /api/geocode?q=...
- /api/air-quality?lat=...&lon=...&city=...&scenario=...
- /api/ai/analyze
- /api/ai/chat
"""

from __future__ import annotations

import json
import math
import mimetypes
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ai_engine import analyze_air_quality, answer_copilot_question, classify_aqi, compute_us_aqi_from_pm25


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CACHE_TTL_SECONDS = 120.0
_TELEMETRY_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_STATIC_MIME_MAP = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}

PRESET_CITIES = [
    {"name": "New Delhi", "country": "India", "admin1": "Delhi", "latitude": 28.6139, "longitude": 77.2090},
    {"name": "London", "country": "United Kingdom", "admin1": "England", "latitude": 51.5072, "longitude": -0.1276},
    {"name": "San Francisco", "country": "United States", "admin1": "California", "latitude": 37.7749, "longitude": -122.4194},
    {"name": "Tokyo", "country": "Japan", "admin1": "Tokyo", "latitude": 35.6762, "longitude": 139.6503},
    {"name": "Beijing", "country": "China", "admin1": "Beijing", "latitude": 39.9042, "longitude": 116.4074},
    {"name": "Paris", "country": "France", "admin1": "Ile-de-France", "latitude": 48.8566, "longitude": 2.3522},
    {"name": "Los Angeles", "country": "United States", "admin1": "California", "latitude": 34.0522, "longitude": -118.2437},
    {"name": "Singapore", "country": "Singapore", "admin1": "Central", "latitude": 1.3521, "longitude": 103.8198},
    {"name": "Bengaluru", "country": "India", "admin1": "Karnataka", "latitude": 12.9716, "longitude": 77.5946},
    {"name": "New York", "country": "United States", "admin1": "New York", "latitude": 40.7128, "longitude": -74.0060},
]


def _fetch_json(url: str, timeout: float = 6.5) -> dict[str, Any] | None:
    req = urllib.request.Request(url, headers={"User-Agent": "AeroPulse-Monitor/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def _build_fallback_telemetry(lat: float, lon: float, city: str) -> dict[str, Any]:
    """Generate deterministic, realistic diurnal air quality telemetry when offline."""
    seed_val = int(abs(lat * 1000) + abs(lon * 1000))
    rng = random.Random(seed_val)
    base_pm25 = 12.0 + (abs(lat) % 25) * 1.4 + rng.uniform(0, 18)
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    times, pm25_l, pm10_l, no2_l, so2_l, co_l, o3_l, dust_l, uv_l, aqi_l = ([] for _ in range(10))
    temp_l, hum_l, wind_l, wdir_l, press_l = ([] for _ in range(5))

    wind_base = rng.uniform(5.0, 16.0)
    wind_dir_base = rng.uniform(30, 320)

    for offset in range(-47, 1):
        dt = now + timedelta(hours=offset)
        hr = dt.hour
        rush = math.exp(-((hr - 8.5) ** 2) / 6.0) + 1.15 * math.exp(-((hr - 19.5) ** 2) / 7.5)
        solar = max(0.0, math.sin((hr - 6) * math.pi / 12.0)) if 6 <= hr <= 18 else 0.0
        noise = rng.uniform(-0.12, 0.14)

        pm25 = max(3.5, base_pm25 * (0.8 + 0.35 * rush + noise))
        pm10 = max(pm25 * 1.3, pm25 * (1.55 + rng.uniform(0.05, 0.35)))
        no2 = max(4.0, (18.0 + base_pm25 * 0.45) * (0.65 + 0.65 * rush + noise))
        so2 = max(1.5, 4.0 + base_pm25 * 0.16 + rng.uniform(-1.0, 2.2))
        co = max(120.0, 260.0 + pm25 * 11.0 + rush * 120.0)
        o3 = max(15.0, 32.0 + solar * 55.0 + rng.uniform(-4.0, 6.0))
        dust = max(1.0, (pm10 - pm25) * 0.55)
        uv = round(solar * 7.5, 1)
        aqi = compute_us_aqi_from_pm25(pm25)

        times.append(dt.strftime("%Y-%m-%dT%H:00"))
        pm25_l.append(round(pm25, 1))
        pm10_l.append(round(pm10, 1))
        no2_l.append(round(no2, 1))
        so2_l.append(round(so2, 1))
        co_l.append(round(co, 1))
        o3_l.append(round(o3, 1))
        dust_l.append(round(dust, 1))
        uv_l.append(uv)
        aqi_l.append(aqi)

        temp_l.append(round(19.0 + solar * 8.0 + rng.uniform(-0.8, 0.8), 1))
        hum_l.append(round(max(25.0, min(92.0, 72.0 - solar * 24.0 + rng.uniform(-3, 3))), 0))
        wind_l.append(round(max(1.5, wind_base + solar * 4.5 + rng.uniform(-2.0, 2.0)), 1))
        wdir_l.append(round((wind_dir_base + offset * 2.5) % 360, 0))
        press_l.append(round(1013.0 + rng.uniform(-3.0, 3.0), 1))

    return {
        "source": "synthetic-fallback",
        "city": city,
        "latitude": lat,
        "longitude": lon,
        "timezone": "UTC",
        "current": {
            "time": times[-1],
            "pm2_5": pm25_l[-1],
            "pm10": pm10_l[-1],
            "nitrogen_dioxide": no2_l[-1],
            "sulphur_dioxide": so2_l[-1],
            "carbon_monoxide": co_l[-1],
            "ozone": o3_l[-1],
            "dust": dust_l[-1],
            "uv_index": uv_l[-1],
            "us_aqi": aqi_l[-1],
            "european_aqi": round(aqi_l[-1] * 0.72, 0),
            "temperature_2m": temp_l[-1],
            "relative_humidity_2m": hum_l[-1],
            "wind_speed_10m": wind_l[-1],
            "wind_direction_10m": wdir_l[-1],
            "surface_pressure": press_l[-1],
        },
        "hourly": {
            "time": times,
            "pm2_5": pm25_l,
            "pm10": pm10_l,
            "nitrogen_dioxide": no2_l,
            "sulphur_dioxide": so2_l,
            "carbon_monoxide": co_l,
            "ozone": o3_l,
            "dust": dust_l,
            "uv_index": uv_l,
            "us_aqi": aqi_l,
            "wind_speed_10m": wind_l,
            "temperature_2m": temp_l,
            "relative_humidity_2m": hum_l,
        },
    }


def fetch_air_quality(lat: float, lon: float, city: str, scenario: str = "live") -> dict[str, Any]:
    """Fetch live Open-Meteo AQ + weather telemetry, build micro-sensor grid, and optionally apply demo scenario."""
    cache_key = (f"{lat:.3f},{lon:.3f}", city.strip().lower())
    now_mono = time.monotonic()
    cached = _TELEMETRY_CACHE.get(cache_key)
    if cached and (now_mono - cached[0]) < CACHE_TTL_SECONDS:
        telemetry = json.loads(json.dumps(cached[1]))
    else:
        telemetry = _fetch_uncached_telemetry(lat, lon, city)
        _TELEMETRY_CACHE[cache_key] = (now_mono, json.loads(json.dumps(telemetry)))

    # Optional interactive AI scenario stress-test overlay
    telemetry = _apply_scenario(telemetry, scenario)
    telemetry["stations"] = _build_micro_stations(telemetry)
    return telemetry


def _fetch_uncached_telemetry(lat: float, lon: float, city: str) -> dict[str, Any]:
    """Fetch live Open-Meteo AQ + weather telemetry with deterministic fallback."""
    aq_params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "hourly": "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,ozone,dust,uv_index,us_aqi,european_aqi",
            "current": "pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,ozone,dust,uv_index,us_aqi,european_aqi",
            "past_days": 2,
            "forecast_days": 1,
            "timezone": "auto",
        }
    )
    wx_params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,surface_pressure",
            "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,surface_pressure",
            "past_days": 2,
            "forecast_days": 1,
            "timezone": "auto",
        }
    )

    aq_data = _fetch_json(f"https://air-quality-api.open-meteo.com/v1/air-quality?{aq_params}")
    wx_data = _fetch_json(f"https://api.open-meteo.com/v1/forecast?{wx_params}")

    if not aq_data or "hourly" not in aq_data or "current" not in aq_data:
        return _build_fallback_telemetry(lat, lon, city)

    aq_hourly = aq_data.get("hourly", {})
    wx_hourly = (wx_data or {}).get("hourly", {})
    aq_curr = aq_data.get("current", {})
    wx_curr = (wx_data or {}).get("current", {})

    times = aq_hourly.get("time", [])
    # Trim future hours so hourly series ends at or near current hour (48h history)
    now_str = aq_curr.get("time", "")
    end_idx = len(times)
    if now_str and now_str[:13] in [t[:13] for t in times]:
        end_idx = [t[:13] for t in times].index(now_str[:13]) + 1
    start_idx = max(0, end_idx - 48)

    def _slice(arr: list[Any], default_val: float = 0.0) -> list[Any]:
        if not arr:
            return [default_val] * (end_idx - start_idx)
        seg = arr[start_idx:end_idx]
        return [default_val if v is None else v for v in seg]

    current = {
        "time": aq_curr.get("time", times[end_idx - 1] if times else ""),
        "pm2_5": aq_curr.get("pm2_5") or 12.0,
        "pm10": aq_curr.get("pm10") or 22.0,
        "nitrogen_dioxide": aq_curr.get("nitrogen_dioxide") or 18.0,
        "sulphur_dioxide": aq_curr.get("sulphur_dioxide") or 4.0,
        "carbon_monoxide": aq_curr.get("carbon_monoxide") or 280.0,
        "ozone": aq_curr.get("ozone") or 45.0,
        "dust": aq_curr.get("dust") or 3.0,
        "uv_index": aq_curr.get("uv_index") or 1.0,
        "us_aqi": aq_curr.get("us_aqi") or compute_us_aqi_from_pm25(aq_curr.get("pm2_5") or 12.0),
        "european_aqi": aq_curr.get("european_aqi") or 30,
        "temperature_2m": wx_curr.get("temperature_2m", 22.0),
        "relative_humidity_2m": wx_curr.get("relative_humidity_2m", 55.0),
        "wind_speed_10m": wx_curr.get("wind_speed_10m", 9.0),
        "wind_direction_10m": wx_curr.get("wind_direction_10m", 210.0),
        "surface_pressure": wx_curr.get("surface_pressure", 1013.0),
    }

    return {
        "source": "open-meteo-live",
        "city": city,
        "latitude": lat,
        "longitude": lon,
        "timezone": aq_data.get("timezone", "UTC"),
        "current": current,
        "hourly": {
            "time": times[start_idx:end_idx],
            "pm2_5": _slice(aq_hourly.get("pm2_5", []), 12.0),
            "pm10": _slice(aq_hourly.get("pm10", []), 22.0),
            "nitrogen_dioxide": _slice(aq_hourly.get("nitrogen_dioxide", []), 18.0),
            "sulphur_dioxide": _slice(aq_hourly.get("sulphur_dioxide", []), 4.0),
            "carbon_monoxide": _slice(aq_hourly.get("carbon_monoxide", []), 280.0),
            "ozone": _slice(aq_hourly.get("ozone", []), 45.0),
            "dust": _slice(aq_hourly.get("dust", []), 3.0),
            "uv_index": _slice(aq_hourly.get("uv_index", []), 1.0),
            "us_aqi": _slice(aq_hourly.get("us_aqi", []), float(current["us_aqi"])),
            "wind_speed_10m": _slice(wx_hourly.get("wind_speed_10m", []), 9.0),
            "temperature_2m": _slice(wx_hourly.get("temperature_2m", []), 22.0),
            "relative_humidity_2m": _slice(wx_hourly.get("relative_humidity_2m", []), 55.0),
        },
    }


def _apply_scenario(telemetry: dict[str, Any], scenario: str) -> dict[str, Any]:
    """Allow testing AI anomaly detection & dispersion response under stress scenarios."""
    if not scenario or scenario == "live":
        telemetry["scenario"] = "live"
        return telemetry

    cur = telemetry["current"]
    hourly = telemetry["hourly"]
    if scenario == "inversion":
        # Morning thermal inversion + rush-hour spike
        cur["wind_speed_10m"] = 2.4
        cur["pm2_5"] = round(cur["pm2_5"] * 2.1 + 28.0, 1)
        cur["nitrogen_dioxide"] = round(cur["nitrogen_dioxide"] * 2.3 + 35.0, 1)
        cur["carbon_monoxide"] = round(cur["carbon_monoxide"] * 1.7 + 260.0, 1)
        cur["us_aqi"] = max(135, compute_us_aqi_from_pm25(cur["pm2_5"]))
        if hourly["us_aqi"]:
            hourly["us_aqi"][-3] = round(hourly["us_aqi"][-3] * 1.35, 1)
            hourly["us_aqi"][-2] = round(hourly["us_aqi"][-2] * 1.75 + 22, 1)
            hourly["us_aqi"][-1] = cur["us_aqi"]
            hourly["pm2_5"][-1] = cur["pm2_5"]
            hourly["nitrogen_dioxide"][-1] = cur["nitrogen_dioxide"]
    elif scenario == "wildfire":
        # Upwind smoke plume intrusion
        cur["pm2_5"] = round(max(85.0, cur["pm2_5"] * 3.4 + 45.0), 1)
        cur["pm10"] = round(max(cur["pm2_5"] * 1.35, cur["pm10"] * 2.2), 1)
        cur["carbon_monoxide"] = round(cur["carbon_monoxide"] * 2.1 + 420.0, 1)
        cur["us_aqi"] = max(168, compute_us_aqi_from_pm25(cur["pm2_5"]))
        if hourly["us_aqi"]:
            hourly["us_aqi"][-4] = round(hourly["us_aqi"][-4] * 1.25, 1)
            hourly["us_aqi"][-3] = round(hourly["us_aqi"][-3] * 1.65 + 25, 1)
            hourly["us_aqi"][-2] = round(hourly["us_aqi"][-2] * 2.05 + 45, 1)
            hourly["us_aqi"][-1] = cur["us_aqi"]
            hourly["pm2_5"][-1] = cur["pm2_5"]
    elif scenario == "clean_front":
        # Strong coastal/frontal washout
        cur["wind_speed_10m"] = 24.5
        cur["pm2_5"] = round(max(4.0, cur["pm2_5"] * 0.35), 1)
        cur["pm10"] = round(max(8.0, cur["pm10"] * 0.4), 1)
        cur["nitrogen_dioxide"] = round(max(5.0, cur["nitrogen_dioxide"] * 0.42), 1)
        cur["us_aqi"] = compute_us_aqi_from_pm25(cur["pm2_5"])
        if hourly["us_aqi"]:
            hourly["us_aqi"][-1] = cur["us_aqi"]
            hourly["pm2_5"][-1] = cur["pm2_5"]

    telemetry["scenario"] = scenario
    return telemetry


def _build_micro_stations(telemetry: dict[str, Any]) -> list[dict[str, Any]]:
    """Create 7 hyperlocal monitoring nodes distributed across the airshed."""
    base_aqi = float(telemetry["current"].get("us_aqi", 50))
    base_pm25 = float(telemetry["current"].get("pm2_5", 14))
    base_no2 = float(telemetry["current"].get("nitrogen_dioxide", 20))
    lat = telemetry["latitude"]
    lon = telemetry["longitude"]

    station_specs = [
        ("STN-01", "Central Civic Plaza", "Urban Core", 0.0, 0.0, 1.04, 1.05),
        ("STN-02", "Ring Road Arterial", "Traffic Corridor", 0.028, -0.032, 1.24, 1.42),
        ("STN-03", "East Industrial Park", "Industrial Zone", -0.024, 0.046, 1.31, 1.18),
        ("STN-04", "Riverside Botanical", "Green Belt", 0.036, 0.025, 0.76, 0.70),
        ("STN-05", "Freight & Rail Hub", "Logistics", -0.041, -0.018, 1.18, 1.28),
        ("STN-06", "North Ridge Campus", "Residential", 0.048, -0.012, 0.84, 0.78),
        ("STN-07", "Harbor / Tech Sector", "Mixed Commercial", -0.014, 0.019, 0.94, 0.96),
    ]

    stations = []
    for sid, name, zone, dlat, dlon, pm_mult, no2_mult in station_specs:
        st_aqi = round(max(5.0, min(500.0, base_aqi * pm_mult)), 0)
        cat = classify_aqi(st_aqi)
        stations.append(
            {
                "id": sid,
                "name": name,
                "zone": zone,
                "lat": round(lat + dlat, 4),
                "lon": round(lon + dlon, 4),
                "dx": round(dlon / 0.055, 2),
                "dy": round(-dlat / 0.055, 2),
                "us_aqi": int(st_aqi),
                "pm2_5": round(base_pm25 * pm_mult, 1),
                "no2": round(base_no2 * no2_mult, 1),
                "status": "online",
                "category": cat["label"],
                "color": cat["color"],
            }
        )
    return stations


def search_cities(query: str) -> list[dict[str, Any]]:
    """Search global cities via Open-Meteo Geocoding with curated fallback."""
    q = query.strip()
    if not q:
        return PRESET_CITIES

    encoded = urllib.parse.urlencode({"name": q, "count": 8, "language": "en", "format": "json"})
    data = _fetch_json(f"https://geocoding-api.open-meteo.com/v1/search?{encoded}", timeout=5.0)
    if data and data.get("results"):
        return [
            {
                "name": item.get("name", ""),
                "country": item.get("country", ""),
                "admin1": item.get("admin1", ""),
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
            }
            for item in data["results"]
            if item.get("latitude") is not None and item.get("longitude") is not None
        ]

    ql = q.lower()
    matches = [c for c in PRESET_CITIES if ql in c["name"].lower() or ql in c["country"].lower()]
    return matches or PRESET_CITIES[:5]


class AeroPulseHandler(BaseHTTPRequestHandler):
    """HTTP request handler for REST API and static frontend."""

    server_version = "AeroPulse/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        # Clean concise server log
        print(f"[{self.log_date_time_string()}] {format % args}", flush=True)

    def _safe_write(self, body: bytes) -> None:
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._safe_write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 2_000_000))
        return json.loads(raw.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "AeroPulse AI Air Quality Monitor",
                    "gemini_env_configured": bool(os.environ.get("GEMINI_API_KEY")),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            )
            return

        if path == "/api/geocode":
            q = (qs.get("q") or [""])[0]
            self._send_json(200, {"results": search_cities(q)})
            return

        if path == "/api/air-quality":
            try:
                lat = float((qs.get("lat") or ["28.6139"])[0])
                lon = float((qs.get("lon") or ["77.2090"])[0])
            except ValueError:
                self._send_json(400, {"error": "Invalid lat/lon coordinates"})
                return
            city = (qs.get("city") or ["New Delhi"])[0]
            scenario = (qs.get("scenario") or ["live"])[0]
            telemetry = fetch_air_quality(lat, lon, city, scenario=scenario)
            analysis = analyze_air_quality(telemetry)
            self._send_json(200, {"telemetry": telemetry, "analysis": analysis})
            return

        self._serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            body = self._read_json_body()
        except (ValueError, json.JSONDecodeError):
            self._send_json(400, {"error": "Invalid JSON request body"})
            return

        if path == "/api/ai/analyze":
            telemetry = body.get("telemetry")
            if not isinstance(telemetry, dict):
                self._send_json(400, {"error": "Missing telemetry object"})
                return
            api_key = body.get("api_key")
            analysis = analyze_air_quality(telemetry, api_key=api_key)
            self._send_json(200, analysis)
            return

        if path == "/api/ai/chat":
            question = str(body.get("question", "")).strip()
            telemetry = body.get("telemetry") or {}
            analysis = body.get("analysis") or {}
            api_key = body.get("api_key")
            if not question:
                self._send_json(400, {"error": "Question is required"})
                return
            reply = answer_copilot_question(question, telemetry, analysis, api_key=api_key)
            self._send_json(200, reply)
            return

        self._send_json(404, {"error": "Endpoint not found"})

    def _serve_static(self, req_path: str) -> None:
        rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
        safe_path = (STATIC_DIR / rel).resolve()
        if not str(safe_path).startswith(str(STATIC_DIR.resolve())) or not safe_path.is_file():
            self._send_json(404, {"error": "Not found"})
            return

        mime = _STATIC_MIME_MAP.get(safe_path.suffix.lower()) or mimetypes.guess_type(str(safe_path))[0]
        content = safe_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self._safe_write(content)


class AeroPulseServer(ThreadingHTTPServer):
    """Threaded HTTP server with fast socket reuse and daemon worker threads."""

    allow_reuse_address = True
    daemon_threads = True


def run_server(host: str = "127.0.0.1", port: int = 8050) -> None:
    """Start threaded HTTP server."""
    server = AeroPulseServer((host, port), AeroPulseHandler)
    print(f"AeroPulse AI Dashboard running at http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AeroPulse server...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
    port = int(os.environ.get("PORT", "8050"))
    run_server(host=host, port=port)
