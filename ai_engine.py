"""
AI Analytics Engine for AeroPulse Air Pollution Monitoring Dashboard.

Provides:
- Diurnal + exponential trend AQI & PM2.5 forecasting with uncertainty bands
- Rolling Z-score and spike anomaly detection
- Multi-pollutant source attribution modeling
- Health risk & policy recommendation synthesis
- Grounded AI Copilot Q&A (with optional Gemini API enhancement)
"""

from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any


AQI_CATEGORIES = [
    (50, "Good", "#10b981", "Air quality is satisfactory; little or no health risk."),
    (100, "Moderate", "#f59e0b", "Acceptable quality; unusually sensitive individuals should limit prolonged outdoor exertion."),
    (150, "Unhealthy for Sensitive Groups", "#f97316", "Sensitive groups (children, elderly, respiratory/cardiac patients) should reduce outdoor exertion."),
    (200, "Unhealthy", "#ef4444", "Everyone may begin to experience health effects; limit prolonged outdoor activity."),
    (300, "Very Unhealthy", "#a855f7", "Health alert: everyone may experience more serious health effects. Avoid outdoor exertion."),
    (500, "Hazardous", "#be123c", "Emergency conditions: remain indoors with HEPA filtration and keep windows sealed."),
]


def classify_aqi(aqi: float) -> dict[str, str]:
    """Return US AQI category label, color hex, and guidance."""
    value = max(0.0, float(aqi))
    for ceiling, label, color, guidance in AQI_CATEGORIES:
        if value <= ceiling:
            return {"label": label, "color": color, "guidance": guidance}
    _, label, color, guidance = AQI_CATEGORIES[-1]
    return {"label": label, "color": color, "guidance": guidance}


def compute_us_aqi_from_pm25(pm25: float) -> int:
    """Compute US EPA AQI sub-index from PM2.5 concentration (ug/m3)."""
    c = max(0.0, float(pm25))
    breakpoints = [
        (0.0, 9.0, 0, 50),
        (9.1, 35.4, 51, 100),
        (35.5, 55.4, 101, 150),
        (55.5, 125.4, 151, 200),
        (125.5, 225.4, 201, 300),
        (225.5, 325.4, 301, 400),
        (325.5, 500.4, 401, 500),
    ]
    for c_low, c_high, i_low, i_high in breakpoints:
        if c <= c_high:
            return round(((i_high - i_low) / (c_high - c_low)) * (c - c_low) + i_low)
    return 500


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        num = float(val)
        return default if math.isnan(num) or math.isinf(num) else num
    except (TypeError, ValueError):
        return default


def _mean_std(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    mu = sum(values) / len(values)
    if len(values) < 2:
        return mu, 0.0
    var = sum((x - mu) ** 2 for x in values) / (len(values) - 1)
    return mu, math.sqrt(max(0.0, var))


def forecast_series(
    hourly_times: list[str],
    hourly_aqi: list[float],
    hourly_pm25: list[float],
    wind_speeds: list[float],
    horizon_hours: int = 24,
) -> list[dict[str, Any]]:
    """
    Generate a 24h-48h AI forecast combining:
    - Diurnal hour-of-day seasonal multipliers learned from recent history
    - Damped Holt linear trend smoothing
    - Wind dispersion adjustment
    - Expanding p10-p90 confidence intervals
    """
    clean_aqi = [_safe_float(v, 45.0) for v in hourly_aqi]
    clean_pm25 = [_safe_float(v, 12.0) for v in hourly_pm25]
    if not clean_aqi:
        return []

    # Build hour-of-day seasonal ratios from observed window
    hour_buckets: dict[int, list[float]] = {h: [] for h in range(24)}
    mean_aqi = max(1.0, sum(clean_aqi) / len(clean_aqi))
    for ts, val in zip(hourly_times, clean_aqi):
        try:
            hr = datetime.fromisoformat(ts.replace("Z", "+00:00")).hour
        except ValueError:
            hr = 0
        hour_buckets[hr].append(val / mean_aqi)

    diurnal_factor = {}
    for h in range(24):
        if hour_buckets[h]:
            raw = sum(hour_buckets[h]) / len(hour_buckets[h])
            diurnal_factor[h] = max(0.72, min(1.35, raw))
        else:
            # Gentle morning/evening rush-hour prior if sparse
            diurnal_factor[h] = 1.0 + 0.08 * math.sin((h - 6) * math.pi / 12.0)

    # Deseasonalized damped trend estimation on last 24 points
    recent = clean_aqi[-min(24, len(clean_aqi)):]
    alpha, beta, phi = 0.42, 0.18, 0.85
    level = recent[0]
    trend = (recent[-1] - recent[0]) / max(1, len(recent) - 1)
    for val in recent[1:]:
        prev_level = level
        level = alpha * val + (1 - alpha) * (level + phi * trend)
        trend = beta * (level - prev_level) + (1 - beta) * phi * trend

    # Residual std for uncertainty calibration
    _, hist_std = _mean_std(recent)
    base_sigma = max(4.5, hist_std * 0.45)

    # Current wind factor (stronger wind disperses pollutants slightly)
    recent_wind = _safe_float(wind_speeds[-1] if wind_speeds else 8.0, 8.0)
    wind_modifier = 1.0 - min(0.12, max(-0.08, (recent_wind - 10.0) * 0.006))

    # Ratio of PM2.5 to AQI for coherent dual-series forecast
    last_aqi = max(1.0, clean_aqi[-1])
    last_pm25 = max(0.5, clean_pm25[-1])
    pm_ratio = last_pm25 / last_aqi

    last_ts_str = hourly_times[-1] if hourly_times else datetime.now().isoformat()
    try:
        base_dt = datetime.fromisoformat(last_ts_str.replace("Z", "+00:00"))
    except ValueError:
        base_dt = datetime.now()

    last_hour_factor = diurnal_factor.get(base_dt.hour, 1.0)
    predictions: list[dict[str, Any]] = []
    damped_acc = 0.0
    for step in range(1, horizon_hours + 1):
        damped_acc += phi ** step
        future_hr = (base_dt.hour + step) % 24
        rel_diurnal = diurnal_factor[future_hr] / max(0.5, last_hour_factor)
        raw_pred = (level + damped_acc * trend) * (0.65 + 0.35 * rel_diurnal) * wind_modifier
        pred_aqi = max(5.0, min(500.0, raw_pred))
        spread = base_sigma * math.sqrt(step) * 0.45
        p10 = max(3.0, pred_aqi - 1.28 * spread)
        p90 = min(500.0, pred_aqi + 1.28 * spread)

        # Format timestamp offset safely by hour arithmetic
        future_ts_epoch = base_dt.timestamp() + step * 3600
        future_iso = datetime.fromtimestamp(future_ts_epoch, tz=base_dt.tzinfo).strftime("%Y-%m-%dT%H:00")

        predictions.append(
            {
                "time": future_iso,
                "step_hour": step,
                "aqi": round(pred_aqi, 1),
                "aqi_p10": round(p10, 1),
                "aqi_p90": round(p90, 1),
                "pm2_5": round(max(1.0, pred_aqi * pm_ratio), 1),
                "confidence": round(max(0.58, 0.96 - step * 0.011), 2),
                "category": classify_aqi(pred_aqi)["label"],
            }
        )
    return predictions


def detect_anomalies(
    hourly_times: list[str],
    hourly_aqi: list[float],
    hourly_pm25: list[float],
    hourly_no2: list[float],
) -> list[dict[str, Any]]:
    """Identify statistical spikes and sudden pollutant surges over the observed window."""
    n = len(hourly_aqi)
    if n < 8:
        return []

    aqi_vals = [_safe_float(v) for v in hourly_aqi]
    pm_vals = [_safe_float(v) for v in hourly_pm25]
    no2_vals = [_safe_float(v) for v in hourly_no2]

    mu_aqi, std_aqi = _mean_std(aqi_vals)
    _, std_pm = _mean_std(pm_vals)
    mu_no2, std_no2 = _mean_std(no2_vals)

    anomalies: list[dict[str, Any]] = []
    start_idx = max(1, n - 48)
    for i in range(start_idx, n):
        z_aqi = (aqi_vals[i] - mu_aqi) / std_aqi if std_aqi > 2.0 else 0.0
        delta_aqi = aqi_vals[i] - aqi_vals[i - 1]
        z_no2 = (no2_vals[i] - mu_no2) / std_no2 if std_no2 > 2.0 else 0.0

        severity = None
        reason = None
        driver = "PM2.5"
        if z_aqi >= 2.0 or delta_aqi >= 22.0:
            severity = "high" if (z_aqi >= 2.6 or delta_aqi >= 35.0) else "medium"
            reason = (
                f"Rapid AQI surge (+{delta_aqi:.0f} pts/hr)"
                if delta_aqi >= 22.0
                else f"Statistically elevated AQI ({z_aqi:.1f} sigma above 48h baseline)"
            )
            driver = "PM2.5 / Particulates" if pm_vals[i] >= no2_vals[i] * 0.6 else "NO2 / Traffic"
        elif z_no2 >= 2.2 and no2_vals[i] > 35.0:
            severity = "medium"
            reason = f"NO2 concentration spike ({no2_vals[i]:.1f} ug/m3, {z_no2:.1f} sigma)"
            driver = "NO2 / Combustion"

        if severity:
            anomalies.append(
                {
                    "time": hourly_times[i] if i < len(hourly_times) else "",
                    "aqi": round(aqi_vals[i], 1),
                    "pm2_5": round(pm_vals[i], 1),
                    "no2": round(no2_vals[i], 1),
                    "z_score": round(max(z_aqi, z_no2), 2),
                    "severity": severity,
                    "driver": driver,
                    "reason": reason,
                }
            )

    # Keep the most significant recent anomalies (max 6)
    anomalies.sort(key=lambda a: (a["severity"] == "high", a["z_score"]), reverse=True)
    return anomalies[:6]


def attribute_sources(current: dict[str, Any], hour_of_day: int) -> list[dict[str, Any]]:
    """
    Estimate likely pollution source shares (%) from pollutant ratios and meteorology.
    Uses domain-grounded heuristics:
    - NO2 + rush-hour pattern -> Vehicular & Urban Traffic
    - PM2.5 / CO ratio + fine particulates -> Biomass / Residential Combustion
    - SO2 + PM2.5 -> Industrial & Power Generation
    - Coarse fraction (PM10 - PM2.5) + dust -> Crustal Dust & Construction
    - O3 + solar hours -> Secondary Photochemical Smog
    """
    pm25 = max(1.0, _safe_float(current.get("pm2_5"), 15.0))
    pm10 = max(pm25, _safe_float(current.get("pm10"), pm25 * 1.6))
    no2 = max(0.5, _safe_float(current.get("nitrogen_dioxide"), 20.0))
    so2 = max(0.2, _safe_float(current.get("sulphur_dioxide"), 5.0))
    co = max(50.0, _safe_float(current.get("carbon_monoxide"), 300.0))
    o3 = max(5.0, _safe_float(current.get("ozone"), 45.0))
    dust = max(0.0, _safe_float(current.get("dust"), max(0.0, pm10 - pm25)))
    wind = max(0.5, _safe_float(current.get("wind_speed_10m"), 8.0))

    rush_hour = 1.25 if (7 <= hour_of_day <= 10 or 17 <= hour_of_day <= 21) else 0.9
    daytime_uv = 1.3 if 11 <= hour_of_day <= 16 else 0.7

    traffic_score = (no2 / 25.0) * 32.0 * rush_hour + (co / 450.0) * 10.0
    industrial_score = (so2 / 8.0) * 26.0 + (pm25 / 40.0) * 10.0
    dust_score = (max(2.0, pm10 - pm25 + dust * 0.4) / 18.0) * 24.0 * (1.0 + min(0.5, wind / 30.0))
    biomass_score = (pm25 / 22.0) * 22.0 + (co / 500.0) * 12.0
    photochemical_score = (o3 / 65.0) * 20.0 * daytime_uv

    raw = [
        ("Vehicular & Urban Traffic", traffic_score, "#38bdf8", "Driven by elevated NO2 and diurnal commute patterns."),
        ("Industrial & Energy", industrial_score, "#a855f7", "Linked to SO2 and baseline fine-particulate emissions."),
        ("Road & Mineral Dust", dust_score, "#f59e0b", "Inferred from coarse PM10-PM2.5 spread and wind resuspension."),
        ("Combustion & Biomass", biomass_score, "#fb7185", "Fine PM2.5 paired with carbon monoxide combustion signature."),
        ("Secondary Photochemical", photochemical_score, "#10b981", "Surface ozone formation from sunlight and precursor NOx/VOCs."),
    ]
    total = max(1e-6, sum(item[1] for item in raw))
    sources = []
    for name, score, color, rationale in raw:
        pct = round((score / total) * 100.0, 1)
        sources.append({"name": name, "share_pct": pct, "color": color, "rationale": rationale})

    sources.sort(key=lambda s: s["share_pct"], reverse=True)
    return sources


def build_recommendations(
    aqi: float,
    dominant_pollutant: str,
    sources: list[dict[str, Any]],
    wind_speed: float,
    forecast_24h: list[dict[str, Any]],
) -> dict[str, Any]:
    """Synthesize executive AI summary, health advisories, and city mitigation actions."""
    cat = classify_aqi(aqi)
    peak_fc = max(forecast_24h, key=lambda x: x["aqi"]) if forecast_24h else {"aqi": aqi, "time": ""}
    min_fc = min(forecast_24h, key=lambda x: x["aqi"]) if forecast_24h else {"aqi": aqi, "time": ""}
    trend_delta = round((forecast_24h[5]["aqi"] - aqi), 1) if len(forecast_24h) >= 6 else 0.0

    trend_word = "improving" if trend_delta < -4 else ("worsening" if trend_delta > 4 else "holding steady")
    top_source = sources[0]["name"] if sources else "Urban Emissions"

    stagnation_risk = "High" if wind_speed < 6.0 else ("Moderate" if wind_speed < 12.0 else "Low")

    executive_summary = (
        f"Air quality is currently {cat['label']} (US AQI {round(aqi)}), led by {dominant_pollutant}. "
        f"AI attribution identifies {top_source} ({sources[0]['share_pct']}%) as the primary contributor. "
        f"With {wind_speed:.1f} km/h winds ({stagnation_risk.lower()} stagnation risk), 6-hour conditions are {trend_word} "
        f"toward a 24h peak of {peak_fc['aqi']:.0f} AQI."
    )

    health_actions = []
    if aqi <= 50:
        health_actions = [
            "Ideal conditions for outdoor exercise, cycling, and open-window ventilation.",
            "Continue routine baseline monitoring for sensitive school and hospital zones.",
        ]
    elif aqi <= 100:
        health_actions = [
            "General population can remain active outdoors; sensitive groups should pace intense exertion.",
            f"Best outdoor window in the next 24h is projected around {min_fc['time'][-5:]} (AQI ~{min_fc['aqi']:.0f}).",
        ]
    elif aqi <= 150:
        health_actions = [
            "Asthma, cardiac, children, and elderly cohorts should shorten prolonged outdoor exposure.",
            "Prefer indoor exercise and activate MERV-13 / HEPA filtration during peak hours.",
            f"Target outdoor errands near {min_fc['time'][-5:]} when AQI dips toward {min_fc['aqi']:.0f}.",
        ]
    else:
        health_actions = [
            "Issue public health alert: avoid vigorous outdoor activity across all demographics.",
            "Wear certified N95/FFP2 respirators outdoors and recirculate indoor HVAC with HEPA filters.",
            "Move school athletics and outdoor municipal shifts indoors until AQI drops below 150.",
        ]

    policy_actions = [
        f"Target {top_source.lower()} controls during peak dispersion bottlenecks.",
        "Deploy dynamic traffic signal green-waves on congested arterial corridors."
        if "Traffic" in top_source
        else "Enforce particulate suppression and stack emission audits in upwind sectors.",
        f"Atmospheric dispersion index: {stagnation_risk} stagnation ({wind_speed:.1f} km/h surface wind).",
    ]

    return {
        "executive_summary": executive_summary,
        "stagnation_risk": stagnation_risk,
        "trend_6h_delta": trend_delta,
        "trend_label": trend_word,
        "peak_24h": peak_fc,
        "best_window_24h": min_fc,
        "health_actions": health_actions,
        "policy_actions": policy_actions,
    }


def _call_gemini_if_configured(prompt: str, api_key: str | None) -> str | None:
    """Optionally call Gemini REST API if user supplies an API key."""
    key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.35, "maxOutputTokens": 450},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            candidates = data.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts", [])
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    return text
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, KeyError):
        return None
    return None


def analyze_air_quality(payload: dict[str, Any], api_key: str | None = None) -> dict[str, Any]:
    """Run full AI pipeline on telemetry payload."""
    city = payload.get("city", "Selected Location")
    current = payload.get("current", {})
    hourly = payload.get("hourly", {})

    times = hourly.get("time", [])
    aqi_series = hourly.get("us_aqi", [])
    pm25_series = hourly.get("pm2_5", [])
    no2_series = hourly.get("nitrogen_dioxide", [])
    wind_series = hourly.get("wind_speed_10m", [])

    cur_pm25 = _safe_float(current.get("pm2_5"), 14.0)
    cur_aqi = _safe_float(current.get("us_aqi"), compute_us_aqi_from_pm25(cur_pm25))
    cur_wind = _safe_float(current.get("wind_speed_10m"), 8.0)

    # Determine dominant pollutant by rough health-index normalization
    pollutant_ratios = {
        "PM2.5": cur_pm25 / 35.4,
        "PM10": _safe_float(current.get("pm10"), 25.0) / 154.0,
        "NO2": _safe_float(current.get("nitrogen_dioxide"), 20.0) / 100.0,
        "O3": _safe_float(current.get("ozone"), 45.0) / 100.0,
        "SO2": _safe_float(current.get("sulphur_dioxide"), 5.0) / 75.0,
    }
    dominant = max(pollutant_ratios, key=pollutant_ratios.get)

    try:
        cur_hr = datetime.fromisoformat(str(current.get("time", "")).replace("Z", "+00:00")).hour
    except ValueError:
        cur_hr = datetime.now().hour

    forecast_24h = forecast_series(times, aqi_series, pm25_series, wind_series, horizon_hours=24)
    anomalies = detect_anomalies(times, aqi_series, pm25_series, no2_series)
    sources = attribute_sources(current, cur_hr)
    recommendations = build_recommendations(cur_aqi, dominant, sources, cur_wind, forecast_24h)

    llm_briefing = None
    if api_key or os.environ.get("GEMINI_API_KEY"):
        prompt = (
            f"You are an atmospheric AI scientist. Provide a concise 3-sentence briefing for {city}.\n"
            f"Current US AQI: {cur_aqi:.0f} ({classify_aqi(cur_aqi)['label']}), Dominant: {dominant}, "
            f"PM2.5: {cur_pm25:.1f} ug/m3, NO2: {_safe_float(current.get('nitrogen_dioxide')):.1f} ug/m3, "
            f"O3: {_safe_float(current.get('ozone')):.1f} ug/m3, Wind: {cur_wind:.1f} km/h.\n"
            f"Top estimated source: {sources[0]['name']} ({sources[0]['share_pct']}%).\n"
            f"24h Peak forecast: {recommendations['peak_24h'].get('aqi')} AQI. "
            f"Anomalies detected: {len(anomalies)}. Give practical health & airshed insight."
        )
        llm_briefing = _call_gemini_if_configured(prompt, api_key)

    return {
        "city": city,
        "category": classify_aqi(cur_aqi),
        "dominant_pollutant": dominant,
        "forecast_24h": forecast_24h,
        "anomalies": anomalies,
        "source_attribution": sources,
        "recommendations": recommendations,
        "ai_mode": "gemini-enhanced" if llm_briefing else "local-ml-engine",
        "llm_briefing": llm_briefing,
    }


def answer_copilot_question(
    question: str,
    telemetry: dict[str, Any],
    analysis: dict[str, Any],
    api_key: str | None = None,
) -> dict[str, str]:
    """Answer user questions grounded in live telemetry and AI analysis."""
    q = question.strip()
    city = telemetry.get("city", "the monitored city")
    cur = telemetry.get("current", {})
    aqi = _safe_float(cur.get("us_aqi"), 50.0)
    pm25 = _safe_float(cur.get("pm2_5"), 12.0)
    pm10 = _safe_float(cur.get("pm10"), 22.0)
    no2 = _safe_float(cur.get("nitrogen_dioxide"), 18.0)
    o3 = _safe_float(cur.get("ozone"), 40.0)
    wind = _safe_float(cur.get("wind_speed_10m"), 8.0)
    humidity = _safe_float(cur.get("relative_humidity_2m"), 55.0)
    recs = analysis.get("recommendations", {})
    sources = analysis.get("source_attribution", [])
    anomalies = analysis.get("anomalies", [])

    # Try optional Gemini API first if key is provided
    llm_prompt = (
        f"You are AeroPulse AI, an air quality monitoring assistant for {city}.\n"
        f"Live Telemetry: US AQI={aqi:.0f} ({analysis.get('category', {}).get('label')}), "
        f"PM2.5={pm25:.1f} ug/m3, PM10={pm10:.1f} ug/m3, NO2={no2:.1f} ug/m3, O3={o3:.1f} ug/m3, "
        f"Wind={wind:.1f} km/h, Humidity={humidity:.0f}%.\n"
        f"Top Source: {sources[0]['name']} ({sources[0]['share_pct']}%) if available.\n"
        f"24h Peak Forecast: {recs.get('peak_24h', {})}, Best Window: {recs.get('best_window_24h', {})}.\n"
        f"Anomalies: {len(anomalies)}.\n"
        f"User question: {q}\n"
        f"Answer concisely, accurately citing the numbers above."
    )
    llm_reply = _call_gemini_if_configured(llm_prompt, api_key)
    if llm_reply:
        return {"answer": llm_reply, "mode": "gemini-enhanced"}

    # Grounded deterministic NL response engine
    ql = q.lower()
    if any(k in ql for k in ("run", "exercise", "jog", "outdoor", "walk", "safe", "mask", "health")):
        best = recs.get("best_window_24h", {})
        best_time = str(best.get("time", ""))[-5:] or "early morning"
        mask_note = "Wearing an N95 mask is advised outdoors." if aqi > 150 else (
            "Sensitive groups should limit intense outdoor cardio." if aqi > 100 else "No respirator needed for healthy adults."
        )
        answer = (
            f"In {city}, current US AQI is {aqi:.0f} ({analysis.get('category', {}).get('label', 'Moderate')}) "
            f"with PM2.5 at {pm25:.1f} ug/m3. {mask_note} "
            f"Our 24h AI forecast places the cleanest outdoor window around {best_time} (projected AQI ~{best.get('aqi', aqi):.0f})."
        )
    elif any(k in ql for k in ("forecast", "tomorrow", "next", "predict", "trend", "peak")):
        peak = recs.get("peak_24h", {})
        best = recs.get("best_window_24h", {})
        answer = (
            f"Over the next 24 hours in {city}, conditions are {recs.get('trend_label', 'steady')} "
            f"(6h delta: {recs.get('trend_6h_delta', 0):+.1f} AQI). "
            f"Peak pollution is projected around {str(peak.get('time', ''))[-5:]} at AQI {peak.get('aqi', aqi):.0f}, "
            f"improving toward AQI {best.get('aqi', aqi):.0f} near {str(best.get('time', ''))[-5:]}."
        )
    elif any(k in ql for k in ("source", "cause", "why", "coming from", "pollutant", "origin")):
        top_two = ", ".join(f"{s['name']} ({s['share_pct']}%)" for s in sources[:2]) if sources else "mixed urban emissions"
        answer = (
            f"The dominant pollutant in {city} is {analysis.get('dominant_pollutant', 'PM2.5')} "
            f"(PM2.5: {pm25:.1f} ug/m3, NO2: {no2:.1f} ug/m3, O3: {o3:.1f} ug/m3). "
            f"AI source attribution estimates the primary contributors are {top_two}, "
            f"with {wind:.1f} km/h winds creating {recs.get('stagnation_risk', 'moderate').lower()} stagnation risk."
        )
    elif any(k in ql for k in ("anomaly", "anomalies", "spike", "alert", "unusual")):
        if anomalies:
            top = anomalies[0]
            answer = (
                f"Detected {len(anomalies)} anomaly event(s) in the last 48 hours. "
                f"Most notable: {top['reason']} at {top['time'][-5:]} (AQI {top['aqi']}, Z-score {top['z_score']}, driver: {top['driver']})."
            )
        else:
            answer = (
                f"No statistically significant pollutant spikes (Z-score >= 2.0) were detected in {city} over the past 48 hours; "
                f"emissions are following a normal diurnal pattern."
            )
    else:
        top_src = sources[0]["name"] if sources else "urban emissions"
        answer = (
            f"{city} Live Snapshot — US AQI: {aqi:.0f} ({analysis.get('category', {}).get('label', '')}), "
            f"PM2.5: {pm25:.1f} ug/m3, PM10: {pm10:.1f} ug/m3, NO2: {no2:.1f} ug/m3, O3: {o3:.1f} ug/m3. "
            f"Primary estimated source: {top_src}. 24h forecast peaks near {recs.get('peak_24h', {}).get('aqi', aqi):.0f} AQI. "
            f"Ask me about outdoor safety, 24h forecasts, pollution sources, or detected anomalies."
        )

    return {"answer": answer, "mode": "local-ml-engine"}
