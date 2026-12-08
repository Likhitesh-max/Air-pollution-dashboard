const FEATURED_CITIES = [
  { name: "New Delhi", country: "India", latitude: 28.6139, longitude: 77.2090 },
  { name: "London", country: "UK", latitude: 51.5072, longitude: -0.1276 },
  { name: "San Francisco", country: "USA", latitude: 37.7749, longitude: -122.4194 },
  { name: "Tokyo", country: "Japan", latitude: 35.6762, longitude: 139.6503 },
  { name: "Beijing", country: "China", latitude: 39.9042, longitude: 116.4074 },
  { name: "Singapore", country: "Singapore", latitude: 1.3521, longitude: 103.8198 },
];

const POLLUTANT_SPECS = [
  { key: "pm2_5", label: "PM2.5", unit: "ug/m3", who24h: 15, maxScale: 110 },
  { key: "pm10", label: "PM10", unit: "ug/m3", who24h: 45, maxScale: 200 },
  { key: "nitrogen_dioxide", label: "NO2", unit: "ug/m3", who24h: 25, maxScale: 120 },
  { key: "ozone", label: "O3", unit: "ug/m3", who24h: 100, maxScale: 180 },
  { key: "sulphur_dioxide", label: "SO2", unit: "ug/m3", who24h: 40, maxScale: 80 },
  { key: "carbon_monoxide", label: "CO", unit: "ug/m3", who24h: 4000, maxScale: 2000 },
];

const state = {
  city: { ...FEATURED_CITIES[0] },
  scenario: "live",
  telemetry: null,
  analysis: null,
  chartMetric: "us_aqi",
  recTab: "health",
  selectedStationId: null,
  geminiKey: sessionStorage.getItem("aeropulse_gemini_key") || "",
  autoRefreshTimer: null,
  searchTimer: null,
  particles: [],
  animFrame: null,
  fetchAbortController: null,
};

const el = (id) => document.getElementById(id);

function formatShortTime(isoStr) {
  if (!isoStr) return "--";
  const match = String(isoStr).match(/(\d{2}:\d{2})/);
  return match ? match[1] : String(isoStr).slice(-5);
}

function getAqiColor(aqi) {
  if (aqi <= 50) return "#10b981";
  if (aqi <= 100) return "#f59e0b";
  if (aqi <= 150) return "#f97316";
  if (aqi <= 200) return "#ef4444";
  if (aqi <= 300) return "#a855f7";
  return "#be123c";
}

function initQuickCities() {
  const container = el("quickCityPills");
  container.innerHTML = "";
  FEATURED_CITIES.forEach((c) => {
    const btn = document.createElement("button");
    btn.className = `city-pill ${c.name === state.city.name ? "active" : ""}`;
    btn.textContent = c.name;
    btn.addEventListener("click", () => selectCity(c));
    container.appendChild(btn);
  });
}

async function selectCity(cityObj) {
  state.city = cityObj;
  state.selectedStationId = null;
  initQuickCities();
  await loadDashboardData();
}

async function loadDashboardData() {
  if (state.fetchAbortController) {
    state.fetchAbortController.abort();
  }
  state.fetchAbortController = new AbortController();

  const { latitude, longitude, name } = state.city;
  el("selectedCityTitle").textContent = `${name}${state.city.country ? `, ${state.city.country}` : ""}`;
  el("dataSourceBadge").textContent = "Syncing...";

  try {
    const params = new URLSearchParams({
      lat: String(latitude),
      lon: String(longitude),
      city: name,
      scenario: state.scenario,
    });
    const res = await fetch(`/api/air-quality?${params.toString()}`, {
      signal: state.fetchAbortController.signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.telemetry = data.telemetry;
    state.analysis = data.analysis;

    // If user configured a Gemini API key in browser session, enrich AI analysis
    if (state.geminiKey) {
      await runAiAnalysisWithKey();
    } else {
      renderAll();
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    console.error("Failed to fetch air quality:", err);
    el("dataSourceBadge").textContent = "Connection Error";
  }
}

async function runAiAnalysisWithKey() {
  if (!state.telemetry) return;
  try {
    const res = await fetch("/api/ai/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        telemetry: state.telemetry,
        api_key: state.geminiKey || null,
      }),
    });
    if (res.ok) {
      state.analysis = await res.json();
    }
  } catch (err) {
    console.warn("AI re-analysis fallback:", err);
  }
  renderAll();
}

function renderAll() {
  if (!state.telemetry || !state.analysis) return;
  renderHeaderMeta();
  renderHeroAqi();
  renderPollutantsAndMeteo();
  renderAiBriefing();
  renderForecastChart();
  renderStations();
  renderSourceAttribution();
  renderAnomalies();
}

function renderHeaderMeta() {
  const { telemetry, analysis } = state;
  const isLive = telemetry.source === "open-meteo-live";
  const srcLabel = isLive ? "Open-Meteo Live" : "Synthetic Baseline";
  el("dataSourceBadge").textContent =
    telemetry.scenario && telemetry.scenario !== "live"
      ? `${srcLabel} • Sim: ${telemetry.scenario}`
      : srcLabel;

  const isGemini = analysis.ai_mode === "gemini-enhanced";
  el("aiModeBadge").textContent = isGemini ? "Gemini + ML Engine" : "Local ML Engine";
  el("lastUpdatedText").textContent = `Updated ${formatShortTime(telemetry.current?.time)} (${telemetry.timezone || "UTC"})`;
}

function renderHeroAqi() {
  const { telemetry, analysis } = state;
  const cur = telemetry.current || {};
  const aqi = Math.round(Number(cur.us_aqi || 0));
  const euAqi = Math.round(Number(cur.european_aqi || 0));
  const cat = analysis.category || { label: "Moderate", color: "#f59e0b", guidance: "" };
  const recs = analysis.recommendations || {};

  document.documentElement.style.setProperty("--aqi-accent", cat.color);
  el("selectedCoords").textContent = `${Number(telemetry.latitude).toFixed(3)}, ${Number(telemetry.longitude).toFixed(3)} • ${telemetry.stations?.length || 7} active sensors`;

  const badge = el("aqiCategoryBadge");
  badge.textContent = cat.label;
  badge.style.color = cat.color;
  badge.style.borderColor = cat.color;
  badge.style.background = `${cat.color}24`;

  el("heroAqiValue").textContent = aqi;
  el("heroEuAqi").textContent = `EU AQI: ${euAqi}`;

  const circumference = 452.4;
  const pct = Math.min(1, Math.max(0.03, aqi / 300));
  el("gaugeFillCircle").style.strokeDashoffset = String(circumference * (1 - pct));

  el("dominantPollutant").textContent = analysis.dominant_pollutant || "PM2.5";
  const delta = Number(recs.trend_6h_delta || 0);
  const deltaSign = delta > 0 ? "+" : "";
  el("trend6hText").textContent = `${deltaSign}${delta.toFixed(1)} AQI (${recs.trend_label || "steady"})`;
  el("stagnationRiskText").textContent = `${recs.stagnation_risk || "Moderate"} Risk`;
  const best = recs.best_window_24h || {};
  el("bestWindowText").textContent = `${formatShortTime(best.time)} (~${Math.round(best.aqi || aqi)} AQI)`;
  el("healthGuidanceText").textContent = cat.guidance || "";
}

function renderPollutantsAndMeteo() {
  const cur = state.telemetry.current || {};
  const grid = el("pollutantGrid");
  grid.innerHTML = "";

  POLLUTANT_SPECS.forEach((spec) => {
    const val = Number(cur[spec.key] ?? 0);
    const ratio = val / spec.who24h;
    const fillPct = Math.min(100, Math.max(6, (val / spec.maxScale) * 100));
    const barColor = ratio <= 0.75 ? "#10b981" : ratio <= 1.25 ? "#f59e0b" : "#ef4444";

    const tile = document.createElement("div");
    tile.className = "pollutant-tile";
    tile.innerHTML = `
      <div class="pollutant-top">
        <span>${spec.label}</span>
        <span style="color:${barColor}">${ratio.toFixed(1)}x WHO</span>
      </div>
      <div class="pollutant-val">${val.toFixed(1)} <small>${spec.unit}</small></div>
      <div class="who-bar"><div class="who-fill" style="width:${fillPct}%;background:${barColor}"></div></div>
      <div class="who-note">WHO ref: ${spec.who24h} ${spec.unit}</div>
    `;
    grid.appendChild(tile);
  });

  const windSpeed = Number(cur.wind_speed_10m ?? 0);
  const windDir = Number(cur.wind_direction_10m ?? 0);
  el("windSpeedVal").textContent = `${windSpeed.toFixed(1)} km/h`;
  el("windArrow").style.transform = `rotate(${windDir}deg)`;
  el("tempVal").textContent = `${Number(cur.temperature_2m ?? 0).toFixed(1)} °C`;
  el("humidityVal").textContent = `${Math.round(Number(cur.relative_humidity_2m ?? 0))}%`;
  el("pressureVal").textContent = `${Math.round(Number(cur.surface_pressure ?? 1013))} hPa`;
  el("uvVal").textContent = `${Number(cur.uv_index ?? 0).toFixed(1)}`;
}

function renderAiBriefing() {
  const { analysis } = state;
  const recs = analysis.recommendations || {};
  el("aiSummaryText").textContent = recs.executive_summary || "";

  const geminiBox = el("geminiBriefingBox");
  if (analysis.llm_briefing) {
    geminiBox.textContent = `Gemini Synthesis: ${analysis.llm_briefing}`;
    geminiBox.classList.remove("hidden");
  } else {
    geminiBox.classList.add("hidden");
  }

  const items = state.recTab === "health" ? recs.health_actions || [] : recs.policy_actions || [];
  const list = el("recommendationsList");
  list.innerHTML = "";
  items.forEach((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    list.appendChild(li);
  });
}

function renderForecastChart() {
  const { telemetry, analysis } = state;
  const hourly = telemetry.hourly || {};
  const metric = state.chartMetric;
  const obsTimes = hourly.time || [];
  const obsRaw = hourly[metric] || [];
  const forecast = analysis.forecast_24h || [];
  const anomalies = analysis.anomalies || [];

  // Build unified series
  const obsPoints = obsTimes.map((t, i) => ({
    time: t,
    val: Number(obsRaw[i] ?? 0),
    kind: "obs",
  }));

  // For NO2/O3 tabs, derive scaled forecast curve if forecast only explicitly models AQI & PM2.5
  const lastObs = obsPoints.length ? obsPoints[obsPoints.length - 1].val : 20;
  const lastAqi = Number((hourly.us_aqi || []).slice(-1)[0] || 50);
  const fcPoints = forecast.map((f) => {
    let val = f.aqi;
    let p10 = f.aqi_p10;
    let p90 = f.aqi_p90;
    if (metric === "pm2_5") {
      const ratio = f.pm2_5 / Math.max(1, f.aqi);
      val = f.pm2_5;
      p10 = f.aqi_p10 * ratio;
      p90 = f.aqi_p90 * ratio;
    } else if (metric !== "us_aqi") {
      const scale = lastObs / Math.max(1, lastAqi);
      val = f.aqi * scale;
      p10 = f.aqi_p10 * scale;
      p90 = f.aqi_p90 * scale;
    }
    return {
      time: f.time,
      val,
      p10,
      p90,
      confidence: f.confidence,
      kind: "fc",
    };
  });

  const allPoints = [...obsPoints, ...fcPoints];
  const svg = el("forecastChartSvg");
  const width = 860;
  const height = 285;
  const pad = { top: 24, right: 24, bottom: 34, left: 46 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  if (!allPoints.length) {
    svg.innerHTML = "";
    return;
  }

  const maxVal = Math.max(
    15,
    ...allPoints.map((p) => (p.p90 !== undefined ? p.p90 : p.val))
  ) * 1.12;

  const xFor = (idx) => pad.left + (idx / Math.max(1, allPoints.length - 1)) * plotW;
  const yFor = (v) => pad.top + plotH - (Math.max(0, v) / maxVal) * plotH;

  let svgParts = [
    `<defs>
      <linearGradient id="obsAreaGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.32" />
        <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.01" />
      </linearGradient>
    </defs>`,
  ];

  // Horizontal grid lines
  for (let g = 0; g <= 4; g++) {
    const val = (maxVal / 4) * g;
    const y = yFor(val);
    svgParts.push(
      `<line x1="${pad.left}" y1="${y}" x2="${width - pad.right}" y2="${y}" stroke="rgba(148,163,184,0.12)" stroke-dasharray="3 4" />`,
      `<text x="${pad.left - 8}" y="${y + 4}" text-anchor="end" fill="#64748b" font-size="11">${Math.round(val)}</text>`
    );
  }

  // Observed area + polyline
  if (obsPoints.length > 1) {
    const obsCoords = obsPoints.map((p, i) => `${xFor(i).toFixed(1)},${yFor(p.val).toFixed(1)}`);
    const lastObsX = xFor(obsPoints.length - 1).toFixed(1);
    const firstObsX = xFor(0).toFixed(1);
    const baseY = (pad.top + plotH).toFixed(1);
    svgParts.push(
      `<polygon points="${firstObsX},${baseY} ${obsCoords.join(" ")} ${lastObsX},${baseY}" fill="url(#obsAreaGrad)" />`,
      `<polyline fill="none" stroke="#38bdf8" stroke-width="2.5" points="${obsCoords.join(" ")}" />`
    );
  }

  // NOW vertical marker
  const splitIdx = Math.max(0, obsPoints.length - 1);
  const nowX = xFor(splitIdx);
  svgParts.push(
    `<line x1="${nowX}" y1="${pad.top}" x2="${nowX}" y2="${pad.top + plotH}" stroke="rgba(226,232,240,0.35)" stroke-dasharray="4 4" />`,
    `<text x="${nowX + 5}" y="${pad.top + 12}" fill="#e2e8f0" font-size="10" font-weight="700">NOW</text>`
  );

  // Forecast P10-P90 uncertainty band + forecast line
  if (fcPoints.length && obsPoints.length) {
    const startIdx = obsPoints.length - 1;
    const bridge = [{ x: xFor(startIdx), y: yFor(obsPoints[startIdx].val) }];
    const upper = [bridge[0]];
    const lower = [bridge[0]];
    const linePts = [`${bridge[0].x.toFixed(1)},${bridge[0].y.toFixed(1)}`];

    fcPoints.forEach((p, k) => {
      const idx = obsPoints.length + k;
      const x = xFor(idx);
      upper.push({ x, y: yFor(p.p90) });
      lower.push({ x, y: yFor(p.p10) });
      linePts.push(`${x.toFixed(1)},${yFor(p.val).toFixed(1)}`);
    });

    const bandPoly = [...upper, ...lower.reverse()].map((pt) => `${pt.x.toFixed(1)},${pt.y.toFixed(1)}`).join(" ");
    svgParts.push(
      `<polygon points="${bandPoly}" fill="rgba(168, 85, 247, 0.20)" />`,
      `<polyline fill="none" stroke="#a855f7" stroke-width="2.5" stroke-dasharray="6 4" points="${linePts.join(" ")}" />`
    );
  }

  // Anomaly markers on observed series
  const anomTimeSet = new Set(anomalies.map((a) => a.time));
  obsPoints.forEach((p, i) => {
    if (anomTimeSet.has(p.time)) {
      const cx = xFor(i);
      const cy = yFor(p.val);
      svgParts.push(
        `<circle cx="${cx}" cy="${cy}" r="7" fill="rgba(239,68,68,0.28)" />`,
        `<circle cx="${cx}" cy="${cy}" r="3.8" fill="#ef4444" stroke="#fff" stroke-width="1.2" />`
      );
    }
  });

  // X-axis labels (every 12 hours)
  allPoints.forEach((p, i) => {
    if (i % 12 === 0 || i === allPoints.length - 1) {
      svgParts.push(
        `<text x="${xFor(i)}" y="${height - 10}" text-anchor="middle" fill="#64748b" font-size="11">${formatShortTime(p.time)}</text>`
      );
    }
  });

  // Hover indicator line & dot
  svgParts.push(
    `<line id="chartCrosshair" x1="0" y1="${pad.top}" x2="0" y2="${pad.top + plotH}" stroke="rgba(56,189,248,0.5)" stroke-width="1" visibility="hidden" />`,
    `<circle id="chartHoverDot" cx="0" cy="0" r="4.5" fill="#38bdf8" stroke="#0f172a" stroke-width="2" visibility="hidden" />`
  );

  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.innerHTML = svgParts.join("");

  const tooltip = el("chartTooltip");
  svg.onmousemove = (evt) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((evt.clientX - rect.left) / rect.width) * width;
    const norm = (relX - pad.left) / plotW;
    const idx = Math.max(0, Math.min(allPoints.length - 1, Math.round(norm * (allPoints.length - 1))));
    const pt = allPoints[idx];
    const cx = xFor(idx);
    const cy = yFor(pt.val);

    const cross = svg.querySelector("#chartCrosshair");
    const dot = svg.querySelector("#chartHoverDot");
    if (cross && dot) {
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", cx);
      dot.setAttribute("cy", cy);
      dot.setAttribute("fill", pt.kind === "fc" ? "#a855f7" : "#38bdf8");
      dot.setAttribute("visibility", "visible");
    }

    const metricLabel = metric === "us_aqi" ? "US AQI" : metric.toUpperCase().replace("_", ".");
    tooltip.innerHTML = `
      <div><strong>${pt.kind === "fc" ? "AI Forecast" : "Observed"} • ${formatShortTime(pt.time)}</strong></div>
      <div>${metricLabel}: <strong>${pt.val.toFixed(1)}</strong></div>
      ${pt.kind === "fc" ? `<div>Band (P10-P90): ${pt.p10.toFixed(0)} - ${pt.p90.toFixed(0)}</div><div>Confidence: ${Math.round(pt.confidence * 100)}%</div>` : ""}
    `;
    tooltip.classList.remove("hidden");
    const tipX = Math.min(rect.width - 170, Math.max(10, evt.clientX - rect.left + 12));
    const tipY = Math.max(8, evt.clientY - rect.top - 55);
    tooltip.style.left = `${tipX}px`;
    tooltip.style.top = `${tipY}px`;
  };
  svg.onmouseleave = () => {
    tooltip.classList.add("hidden");
    const cross = svg.querySelector("#chartCrosshair");
    const dot = svg.querySelector("#chartHoverDot");
    if (cross) cross.setAttribute("visibility", "hidden");
    if (dot) dot.setAttribute("visibility", "hidden");
  };
}

function renderStations() {
  const stations = state.telemetry.stations || [];
  el("stationCountBadge").textContent = `${stations.length} Online`;
  const list = el("stationList");
  list.innerHTML = "";

  stations.forEach((st) => {
    const row = document.createElement("div");
    row.className = `station-row ${state.selectedStationId === st.id ? "active" : ""}`;
    row.innerHTML = `
      <div>
        <strong>${st.name}</strong>
        <span style="color:#64748b;margin-left:6px;font-size:0.72rem">${st.zone}</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px">
        <span style="color:#94a3b8;font-size:0.72rem">PM2.5 ${st.pm2_5}</span>
        <strong style="color:${st.color}">AQI ${st.us_aqi}</strong>
      </div>
    `;
    row.addEventListener("click", () => focusStation(st));
    list.appendChild(row);
  });

  startMapAnimation();
}

function focusStation(st) {
  state.selectedStationId = st.id;
  el("stationHoverInfo").innerHTML =
    `<strong>${st.id} • ${st.name}</strong> (${st.zone}) — US AQI <strong>${st.us_aqi}</strong> (${st.category}), PM2.5: ${st.pm2_5} ug/m3, NO2: ${st.no2} ug/m3`;
  renderStations();
}

function startMapAnimation() {
  const canvas = el("airshedMapCanvas");
  const ctx = canvas.getContext("2d");
  if (state.animFrame) cancelAnimationFrame(state.animFrame);

  const w = canvas.width;
  const h = canvas.height;
  const stations = state.telemetry?.stations || [];
  const cur = state.telemetry?.current || {};
  const windDeg = Number(cur.wind_direction_10m ?? 210);
  const windSpd = Number(cur.wind_speed_10m ?? 8);
  const rad = ((windDeg - 90) * Math.PI) / 180;
  const vx = Math.cos(rad) * (0.35 + windSpd * 0.045);
  const vy = Math.sin(rad) * (0.35 + windSpd * 0.045);

  if (!state.particles.length) {
    for (let i = 0; i < 42; i++) {
      state.particles.push({
        x: Math.random() * w,
        y: Math.random() * h,
        life: Math.random() * 100,
      });
    }
  }

  const stationCoords = stations.map((st) => ({
    st,
    x: w * 0.5 + st.dx * (w * 0.36),
    y: h * 0.5 + st.dy * (h * 0.36),
  }));

  canvas.onclick = (evt) => {
    const rect = canvas.getBoundingClientRect();
    const mx = ((evt.clientX - rect.left) / rect.width) * w;
    const my = ((evt.clientY - rect.top) / rect.height) * h;
    let closest = null;
    let bestDist = 24;
    stationCoords.forEach(({ st, x, y }) => {
      const d = Math.hypot(mx - x, my - y);
      if (d < bestDist) {
        bestDist = d;
        closest = st;
      }
    });
    if (closest) focusStation(closest);
  };

  function drawFrame() {
    ctx.clearRect(0, 0, w, h);

    // Subtle geospatial radar grid
    ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
    ctx.lineWidth = 1;
    for (let gx = 40; gx < w; gx += 48) {
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, h);
      ctx.stroke();
    }
    for (let gy = 36; gy < h; gy += 48) {
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(w, gy);
      ctx.stroke();
    }
    [58, 108, 158].forEach((r) => {
      ctx.beginPath();
      ctx.arc(w / 2, h / 2, r, 0, Math.PI * 2);
      ctx.stroke();
    });

    // Dispersion plumes around each sensor
    stationCoords.forEach(({ st, x, y }) => {
      const grad = ctx.createRadialGradient(x, y, 4, x, y, 52);
      grad.addColorStop(0, `${st.color}55`);
      grad.addColorStop(1, "transparent");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(x, y, 52, 0, Math.PI * 2);
      ctx.fill();
    });

    // Animated wind drift vectors
    ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";
    ctx.lineWidth = 1.4;
    state.particles.forEach((p) => {
      const nx = p.x + vx * 5;
      const ny = p.y + vy * 5;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(nx, ny);
      ctx.stroke();
      p.x += vx;
      p.y += vy;
      if (p.x < 0) p.x = w;
      if (p.x > w) p.x = 0;
      if (p.y < 0) p.y = h;
      if (p.y > h) p.y = 0;
    });

    // Station nodes
    stationCoords.forEach(({ st, x, y }) => {
      const isSelected = st.id === state.selectedStationId;
      ctx.beginPath();
      ctx.arc(x, y, isSelected ? 9.5 : 7, 0, Math.PI * 2);
      ctx.fillStyle = st.color;
      ctx.fill();
      ctx.lineWidth = isSelected ? 2.5 : 1.5;
      ctx.strokeStyle = isSelected ? "#ffffff" : "#060b16";
      ctx.stroke();

      ctx.fillStyle = "#e2e8f0";
      ctx.font = "600 10px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(`${st.us_aqi}`, x, y - 11);
    });

    state.animFrame = requestAnimationFrame(drawFrame);
  }
  drawFrame();
}

function renderSourceAttribution() {
  const sources = state.analysis.source_attribution || [];
  const bar = el("sourceStackedBar");
  const list = el("sourceBreakdown");
  bar.innerHTML = "";
  list.innerHTML = "";

  sources.forEach((s) => {
    const seg = document.createElement("div");
    seg.className = "stack-seg";
    seg.style.width = `${s.share_pct}%`;
    seg.style.background = s.color;
    seg.title = `${s.name}: ${s.share_pct}%`;
    bar.appendChild(seg);

    const item = document.createElement("div");
    item.className = "source-item";
    item.innerHTML = `
      <div class="source-head">
        <span class="source-name"><i class="dot" style="background:${s.color}"></i>${s.name}</span>
        <strong>${s.share_pct}%</strong>
      </div>
      <div class="source-desc">${s.rationale}</div>
    `;
    list.appendChild(item);
  });
}

function renderAnomalies() {
  const anomalies = state.analysis.anomalies || [];
  el("anomalyCountBadge").textContent = `${anomalies.length} Alert${anomalies.length === 1 ? "" : "s"}`;
  const feed = el("anomalyFeed");
  feed.innerHTML = "";

  if (!anomalies.length) {
    feed.innerHTML = `<div class="empty-state">No statistical anomalies (&ge; 2.0&sigma;) detected across the last 48 hours.</div>`;
    return;
  }

  anomalies.forEach((a) => {
    const item = document.createElement("div");
    item.className = `anomaly-item ${a.severity}`;
    item.innerHTML = `
      <div class="anomaly-top">
        <span>${a.driver}</span>
        <span>${formatShortTime(a.time)} • ${a.z_score}&sigma;</span>
      </div>
      <div class="anomaly-reason">${a.reason}</div>
      <div class="anomaly-meta">AQI ${a.aqi} • PM2.5 ${a.pm2_5} ug/m3 • NO2 ${a.no2} ug/m3</div>
    `;
    feed.appendChild(item);
  });
}

// Search autocomplete
async function handleSearchInput(val) {
  const dropdown = el("searchDropdown");
  const q = val.trim();
  if (q.length < 2) {
    dropdown.classList.add("hidden");
    return;
  }
  try {
    const res = await fetch(`/api/geocode?q=${encodeURIComponent(q)}`);
    const data = await res.json();
    const results = data.results || [];
    dropdown.innerHTML = "";
    if (!results.length) {
      dropdown.classList.add("hidden");
      return;
    }
    results.forEach((item) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-item";
      const region = [item.admin1, item.country].filter(Boolean).join(", ");
      btn.innerHTML = `<span>${item.name}</span><small>${region}</small>`;
      btn.addEventListener("click", () => {
        dropdown.classList.add("hidden");
        el("citySearchInput").value = "";
        selectCity(item);
      });
      dropdown.appendChild(btn);
    });
    dropdown.classList.remove("hidden");
  } catch (err) {
    console.warn("Geocode error:", err);
  }
}

// Copilot Chat
async function submitCopilotQuestion(questionText) {
  const q = questionText.trim();
  if (!q) return;
  const box = el("chatMessages");

  const userDiv = document.createElement("div");
  userDiv.className = "chat-msg user";
  userDiv.textContent = q;
  box.appendChild(userDiv);

  const botDiv = document.createElement("div");
  botDiv.className = "chat-msg bot";
  botDiv.textContent = "Analyzing live telemetry...";
  box.appendChild(botDiv);
  box.scrollTop = box.scrollHeight;

  try {
    const res = await fetch("/api/ai/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: q,
        telemetry: state.telemetry,
        analysis: state.analysis,
        api_key: state.geminiKey || null,
      }),
    });
    const data = await res.json();
    botDiv.textContent = data.answer || "Unable to generate a response right now.";
  } catch (err) {
    botDiv.textContent = "Error reaching AI Copilot endpoint.";
  }
  box.scrollTop = box.scrollHeight;
}

function setupEventListeners() {
  el("citySearchInput").addEventListener("input", (e) => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => handleSearchInput(e.target.value), 260);
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".search-wrap")) {
      el("searchDropdown").classList.add("hidden");
    }
  });

  el("scenarioSelect").addEventListener("change", (e) => {
    state.scenario = e.target.value;
    loadDashboardData();
  });

  el("refreshBtn").addEventListener("click", () => loadDashboardData());

  el("autoRefreshToggle").addEventListener("change", (e) => {
    clearInterval(state.autoRefreshTimer);
    if (e.target.checked) {
      state.autoRefreshTimer = setInterval(loadDashboardData, 60000);
    }
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.recTab = btn.dataset.tab;
      renderAiBriefing();
    });
  });

  document.querySelectorAll(".metric-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".metric-tab").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.chartMetric = btn.dataset.metric;
      renderForecastChart();
    });
  });

  el("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = el("chatInput");
    const q = input.value;
    input.value = "";
    submitCopilotQuestion(q);
  });

  document.querySelectorAll(".chip-btn").forEach((chip) => {
    chip.addEventListener("click", () => submitCopilotQuestion(chip.dataset.q));
  });

  // Settings Modal
  el("settingsBtn").addEventListener("click", () => {
    el("geminiKeyInput").value = state.geminiKey;
    el("settingsModal").classList.remove("hidden");
  });
  el("closeSettingsBtn").addEventListener("click", () => el("settingsModal").classList.add("hidden"));
  el("clearKeyBtn").addEventListener("click", () => {
    state.geminiKey = "";
    sessionStorage.removeItem("aeropulse_gemini_key");
    el("geminiKeyInput").value = "";
    el("settingsModal").classList.add("hidden");
    loadDashboardData();
  });
  el("saveKeyBtn").addEventListener("click", () => {
    state.geminiKey = el("geminiKeyInput").value.trim();
    if (state.geminiKey) {
      sessionStorage.setItem("aeropulse_gemini_key", state.geminiKey);
    } else {
      sessionStorage.removeItem("aeropulse_gemini_key");
    }
    el("settingsModal").classList.add("hidden");
    runAiAnalysisWithKey();
  });
}

// Bootstrap
initQuickCities();
setupEventListeners();
loadDashboardData();
state.autoRefreshTimer = setInterval(loadDashboardData, 60000);
