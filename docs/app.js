/* PULSE Live Dashboard Frontend Engine */
let STATE = {
  data: null,
  activeTab: "overview",
  actCategory: "all",
  actSource: "all",
};

const $ = (id) => document.getElementById(id);

function showToast(msg, duration = 3600) {
  const wrap = $("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

/* ==================== SVG RING GAUGE RENDERER ==================== */
function renderRingSvg(containerId, {
  pct,
  displayVal,
  subLabel,
  size = 120,
  strokeWidth = 9.5,
  colorStart,
  colorEnd,
  textColor,
}) {
  const el = $(containerId);
  if (!el) return;
  const r = (size - strokeWidth * 2) / 2;
  const cx = size / 2;
  const cy = size / 2;
  const circ = 2 * Math.PI * r;
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const offset = circ * (1 - clamped / 100);
  const gradId = `grad_${containerId}`;
  const isMini = size <= 100;

  el.innerHTML = `
    <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
      <defs>
        <linearGradient id="${gradId}" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="${colorStart}" />
          <stop offset="100%" stop-color="${colorEnd || colorStart}" />
        </linearGradient>
      </defs>
      <circle
        cx="${cx}" cy="${cy}" r="${r}"
        fill="none"
        stroke="var(--track-gray)"
        stroke-width="${strokeWidth}"
      />
      <circle
        cx="${cx}" cy="${cy}" r="${r}"
        fill="none"
        stroke="url(#${gradId})"
        stroke-width="${strokeWidth}"
        stroke-linecap="round"
        stroke-dasharray="${circ.toFixed(2)}"
        stroke-dashoffset="${offset.toFixed(2)}"
        transform="rotate(-90 ${cx} ${cy})"
      />
      <text
        x="${cx}" y="${cy - (isMini ? 2 : 3)}"
        text-anchor="middle"
        dominant-baseline="central"
        fill="${textColor || colorStart}"
        font-size="${isMini ? '25' : '27'}"
        font-weight="800"
      >${displayVal}</text>
      <text
        x="${cx}" y="${cy + (isMini ? 17 : 20)}"
        text-anchor="middle"
        dominant-baseline="central"
        fill="var(--text-muted)"
        font-size="${isMini ? '9.5' : '10'}"
        font-weight="700"
        letter-spacing="0.06em"
      >${subLabel}</text>
    </svg>
  `;
}

/* ==================== CONTRIBUTORS BARS ==================== */
function renderContributors(containerId, items) {
  const el = $(containerId);
  if (!el) return;
  el.innerHTML = items.map((c) => `
    <div class="contrib-item">
      <div class="contrib-item-head">
        <span class="contrib-label">${c.label}</span>
        <span class="contrib-score ${c.color}">${c.score}</span>
      </div>
      <div class="contrib-track">
        <div class="contrib-fill ${c.color}" style="width: ${Math.min(100, c.score)}%"></div>
      </div>
      <div class="contrib-detail">${c.detail}</div>
    </div>
  `).join("");
}

/* ==================== 14-DAY SLEEP BAR CHART ==================== */
function renderSleep14dChart(history) {
  const wrap = $("sleep14dChart");
  if (!wrap || !history || !history.length) return;
  const W = 500, H = 104;
  const padL = 22, padR = 8, padT = 10, padB = 20;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const maxY = 9.5;
  const yPos = (hrs) => padT + plotH - (Math.min(maxY, hrs) / maxY) * plotH;

  const step = plotW / history.length;
  const barW = Math.min(16, step * 0.54);
  const colorMap = {
    good: "#58c496",
    steady: "#7f8ce6",
    low: "#e59866",
  };

  const y7 = yPos(7);
  let barsSvg = "";
  let xLabelsSvg = "";

  history.forEach((d, idx) => {
    const cx = padL + idx * step + step / 2;
    const bx = cx - barW / 2;
    const by = yPos(d.hours);
    const bh = Math.max(4, padT + plotH - by);
    const fill = colorMap[d.tier] || "#7f8ce6";
    barsSvg += `
      <rect
        class="sleep-bar-rect"
        data-idx="${idx}"
        x="${bx.toFixed(1)}" y="${by.toFixed(1)}"
        width="${barW.toFixed(1)}" height="${bh.toFixed(1)}"
        rx="4" fill="${fill}"
      />
    `;
    if (idx % 2 === 0 || idx === history.length - 1) {
      xLabelsSvg += `
        <text x="${cx.toFixed(1)}" y="${H - 4}" text-anchor="middle" fill="var(--text-muted)" font-size="9.5">${d.label}</text>
      `;
    }
  });

  const yTicks = [0, 2, 4, 6, 9].map((v) => `
    <text x="${padL - 6}" y="${yPos(v) + 3}" text-anchor="end" fill="var(--text-muted)" font-size="9.5">${v}</text>
  `).join("");

  wrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="100%" preserveAspectRatio="none">
      ${yTicks}
      <line x1="${padL}" y1="${y7.toFixed(1)}" x2="${W - padR}" y2="${y7.toFixed(1)}" stroke="#34d399" stroke-width="1" stroke-dasharray="4 3" opacity="0.75" />
      <text x="${W - padR - 2}" y="${y7 - 3}" text-anchor="end" fill="#10b981" font-size="9" font-weight="600">7h</text>
      ${barsSvg}
      ${xLabelsSvg}
    </svg>
  `;

  wrap.querySelectorAll(".sleep-bar-rect").forEach((rect) => {
    rect.addEventListener("mousemove", (e) => {
      const item = history[Number(rect.dataset.idx)];
      showTooltip(e.clientX, e.clientY, `
        <div style="font-weight:700;margin-bottom:3px">${item.date} 睡眠</div>
        <div>总时长: <strong>${Math.floor(item.minutes / 60)}h ${item.minutes % 60}m</strong> (评分 ${item.score})</div>
        <div style="color:#94a3b8;font-size:11px">深睡 ${item.deep_min}m · 核心 ${item.core_min}m · REM ${item.rem_min}m</div>
      `);
    });
    rect.addEventListener("mouseleave", hideTooltip);
  });
}

/* ==================== 4D DIAMOND RADAR (ATHLETIC TAB) ==================== */
function render4dRadar(radar) {
  const wrap = $("radar4dSvgWrap");
  if (!wrap || !radar) return;
  $("radarCardTitle").textContent = `运动四维雷达 (当前 vs ${radar.peak_year} 巅峰)`;
  $("radarEfMeta").textContent = `近 6 周 ${radar.total_hours_6w}h · ${radar.sessions_6w} 次训练`;
  $("radarLegendPeak").textContent = `${radar.peak_year} 巅峰`;

  const W = 380, H = 235;
  const cx = W / 2, cy = H / 2 + 2;
  const R = 76;
  const axes = radar.axes; // [top, right, bottom, left]
  const dirs = [
    [0, -1], // top: 基础有氧
    [1, 0],  // right: 乳酸阈速度
    [0, 1],  // bottom: 耐力储备
    [-1, 0], // left: 爬坡与腿力
  ];

  const pt = (dirIdx, pct) => {
    const scale = (Math.max(0, Math.min(100, pct)) / 100) * R;
    return [cx + dirs[dirIdx][0] * scale, cy + dirs[dirIdx][1] * scale];
  };

  const ringsSvg = [0.25, 0.5, 0.75, 1.0].map((lvl) => {
    const pts = dirs.map((d) => `${cx + d[0] * R * lvl},${cy + d[1] * R * lvl}`).join(" ");
    return `<polygon points="${pts}" fill="none" stroke="var(--border-card)" stroke-width="1" />`;
  }).join("");

  const axisLines = dirs.map((d) =>
    `<line x1="${cx}" y1="${cy}" x2="${cx + d[0] * R}" y2="${cy + d[1] * R}" stroke="var(--border-card)" stroke-width="1" />`
  ).join("");

  const peakPts = axes.map((a, i) => pt(i, a.peak).join(",")).join(" ");
  const curCoords = axes.map((a, i) => pt(i, a.current));
  const curPts = curCoords.map((c) => c.join(",")).join(" ");

  const labelPos = [
    { x: cx, y: cy - R - 22, anchor: "middle" },
    { x: cx + R + 14, y: cy - 4, anchor: "start" },
    { x: cx, y: cy + R + 18, anchor: "middle" },
    { x: cx - R - 14, y: cy - 4, anchor: "end" },
  ];

  const labelsSvg = axes.map((a, i) => `
    <text x="${labelPos[i].x}" y="${labelPos[i].y}" text-anchor="${labelPos[i].anchor}" fill="var(--text-main)" font-size="11.5" font-weight="700">${a.label}</text>
    <text x="${labelPos[i].x}" y="${labelPos[i].y + 14}" text-anchor="${labelPos[i].anchor}" fill="var(--text-muted)" font-size="10.5">${a.current} / 巅峰${a.peak}</text>
  `).join("");

  const dotsSvg = curCoords.map(([x, y]) =>
    `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="#2563eb" stroke="#ffffff" stroke-width="1.5" />`
  ).join("");

  wrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="100%">
      ${ringsSvg}
      ${axisLines}
      <polygon points="${peakPts}" fill="rgba(234, 88, 12, 0.06)" stroke="#ea580c" stroke-width="1.6" stroke-dasharray="4 3" />
      <polygon points="${curPts}" fill="rgba(37, 99, 235, 0.14)" stroke="#2563eb" stroke-width="2.1" />
      ${dotsSvg}
      ${labelsSvg}
    </svg>
  `;

  $("radarBarsList").innerHTML = axes.map((a) => `
    <div class="radar-bar-row">
      <span class="radar-bar-name">${a.label}</span>
      <div class="radar-bar-track">
        <div class="radar-bar-fill ${a.color}" style="width: ${a.current}%"></div>
      </div>
      <span class="radar-bar-meta">${a.meta}</span>
    </div>
  `).join("");
}

/* ==================== 28-DAY READINESS TREND CHART ==================== */
function renderReadiness28dChart(series) {
  const wrap = $("readiness28dChart");
  if (!wrap || !series || !series.length) return;

  const W = 740, H = 212;
  const padL = 34, padR = 16, padT = 16, padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const minY = 20, maxY = 102;

  const xAt = (i) => padL + (i / Math.max(1, series.length - 1)) * plotW;
  const yAt = (v) => padT + plotH - ((Math.max(minY, Math.min(maxY, v)) - minY) / (maxY - minY)) * plotH;

  const pts = series.map((d, i) => [xAt(i), yAt(d.score)]);
  const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const areaD = `${lineD} L${pts[pts.length - 1][0].toFixed(1)},${padT + plotH} L${pts[0][0].toFixed(1)},${padT + plotH} Z`;

  const gridLines = [20, 40, 60, 80, 100].map((v) => `
    <line x1="${padL}" y1="${yAt(v).toFixed(1)}" x2="${W - padR}" y2="${yAt(v).toFixed(1)}" stroke="var(--border-subtle)" stroke-width="1" />
    <text x="${padL - 8}" y="${yAt(v) + 3.5}" text-anchor="end" fill="var(--text-muted)" font-size="10.5">${v}</text>
  `).join("");

  const y70 = yAt(70);
  const xTicksIdx = [0, 4, 8, 12, 16, 20, 24, series.length - 1];
  const xLabels = [...new Set(xTicksIdx)].map((idx) => {
    if (!series[idx]) return "";
    return `<text x="${xAt(idx).toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5">${series[idx].label}</text>`;
  }).join("");

  const dots = pts.map((p, i) => `
    <circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.8" fill="#10b981" stroke="#ffffff" stroke-width="1.2" />
  `).join("");

  wrap.innerHTML = `
    <svg id="svgReadiness28" viewBox="0 0 ${W} ${H}" width="100%" height="100%">
      <defs>
        <linearGradient id="readyAreaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#10b981" stop-opacity="0.22" />
          <stop offset="100%" stop-color="#10b981" stop-opacity="0.01" />
        </linearGradient>
      </defs>
      ${gridLines}
      <line x1="${padL}" y1="${y70.toFixed(1)}" x2="${W - padR}" y2="${y70.toFixed(1)}" stroke="#10b981" stroke-width="1.2" stroke-dasharray="5 4" />
      <rect x="${W - padR - 54}" y="${y70 - 9}" width="48" height="17" rx="6" fill="rgba(16, 185, 129, 0.14)" />
      <text x="${W - padR - 30}" y="${y70 + 3}" text-anchor="middle" fill="#059669" font-size="10" font-weight="700">良好 70</text>
      <path d="${areaD}" fill="url(#readyAreaGrad)" />
      <path d="${lineD}" fill="none" stroke="#22a06b" stroke-width="2.2" stroke-linejoin="round" />
      <line id="rdyCrosshair" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="#64748b" stroke-width="1" stroke-dasharray="3 3" visibility="hidden" />
      ${dots}
      ${xLabels}
      <rect id="rdyHoverZone" x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="transparent" style="cursor:crosshair" />
    </svg>
  `;

  const svg = $("svgReadiness28");
  const cross = $("rdyCrosshair");
  const zone = $("rdyHoverZone");

  zone.addEventListener("mousemove", (e) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    const idx = Math.max(0, Math.min(series.length - 1, Math.round(((relX - padL) / plotW) * (series.length - 1))));
    const item = series[idx];
    const cx = xAt(idx);
    cross.setAttribute("x1", cx.toFixed(1));
    cross.setAttribute("x2", cx.toFixed(1));
    cross.setAttribute("visibility", "visible");

    showTooltip(e.clientX, e.clientY, `
      <div style="font-weight:700;margin-bottom:4px">${item.label}</div>
      <div style="display:flex;align-items:center;gap:6px;margin-bottom:3px">
        <span style="width:7px;height:7px;border-radius:50%;background:#34d399;display:inline-block"></span>
        <span>准备指数</span>
        <strong style="margin-left:auto">${item.score} / 100</strong>
      </div>
      <div style="color:#cbd5e1;font-size:11px">${item.state} · 恢复需 ${item.recovery_hours}h</div>
    `);
  });

  zone.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    hideTooltip();
  });
}

/* ==================== 90-DAY PMC CHART (CTL / ATL / TSB) ==================== */
function renderPmc90dChart(series) {
  const wrap = $("pmc90dChart");
  if (!wrap || !series || !series.length) return;

  const W = 1320, H = 250;
  const padL = 44, padR = 18, padT = 16, padB = 28;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let minV = -65, maxV = 135;
  series.forEach((d) => {
    minV = Math.min(minV, d.tsb - 10, d.ctl - 5);
    maxV = Math.max(maxV, d.atl + 12, d.ctl + 12);
  });
  minV = Math.floor(minV);
  maxV = Math.ceil(maxV);

  const xAt = (i) => padL + (i / Math.max(1, series.length - 1)) * plotW;
  const yAt = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;
  const yZero = yAt(0);

  const buildPath = (key) =>
    series.map((d, i) => `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yAt(d[key]).toFixed(1)}`).join(" ");

  const ctlPath = buildPath("ctl");
  const atlPath = buildPath("atl");
  const tsbPath = buildPath("tsb");
  const ctlArea = `${ctlPath} L${xAt(series.length - 1).toFixed(1)},${yZero.toFixed(1)} L${xAt(0).toFixed(1)},${yZero.toFixed(1)} Z`;

  const yStops = [minV, Math.round(minV * 0.4), Math.round(maxV * 0.16), Math.round(maxV * 0.58), maxV];
  const gridSvg = yStops.map((v) => `
    <line x1="${padL}" y1="${yAt(v).toFixed(1)}" x2="${W - padR}" y2="${yAt(v).toFixed(1)}" stroke="var(--border-subtle)" stroke-width="1" />
    <text x="${padL - 8}" y="${yAt(v) + 3.5}" text-anchor="end" fill="var(--text-muted)" font-size="10.5">${v}</text>
  `).join("");

  const xTickIndices = [0, 12, 24, 36, 48, 60, 72, 84, series.length - 1];
  const xLabels = [...new Set(xTickIndices)].map((idx) => {
    if (!series[idx]) return "";
    return `<text x="${xAt(idx).toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--text-muted)" font-size="10.5">${series[idx].label}</text>`;
  }).join("");

  wrap.innerHTML = `
    <svg id="svgPmc90" viewBox="0 0 ${W} ${H}" width="100%" height="100%">
      <defs>
        <linearGradient id="ctlAreaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#3b82f6" stop-opacity="0.22" />
          <stop offset="100%" stop-color="#3b82f6" stop-opacity="0.03" />
        </linearGradient>
      </defs>
      ${gridSvg}
      <line x1="${padL}" y1="${yZero.toFixed(1)}" x2="${W - padR}" y2="${yZero.toFixed(1)}" stroke="#94a3b8" stroke-width="1.1" stroke-dasharray="5 4" />
      <rect x="${W - padR - 50}" y="${(yZero - 20).toFixed(1)}" width="44" height="16" rx="5" fill="var(--bg-subcard)" opacity="0.92" />
      <text x="${W - padR - 28}" y="${(yZero - 9).toFixed(1)}" text-anchor="middle" fill="var(--text-muted)" font-size="10" font-weight="600">平衡 0</text>

      <path d="${ctlArea}" fill="url(#ctlAreaGrad)" />
      <path d="${tsbPath}" fill="none" stroke="#16a34a" stroke-width="1.7" stroke-dasharray="5 3.5" />
      <path d="${atlPath}" fill="none" stroke="#ea580c" stroke-width="2" stroke-linejoin="round" />
      <path d="${ctlPath}" fill="none" stroke="#2563eb" stroke-width="2.3" stroke-linejoin="round" />

      <line id="pmcCrosshair" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="#64748b" stroke-width="1" stroke-dasharray="3 3" visibility="hidden" />
      ${xLabels}
      <rect id="pmcHoverZone" x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="transparent" style="cursor:crosshair" />
    </svg>
  `;

  const svg = $("svgPmc90");
  const cross = $("pmcCrosshair");
  const zone = $("pmcHoverZone");

  zone.addEventListener("mousemove", (e) => {
    const rect = svg.getBoundingClientRect();
    const relX = ((e.clientX - rect.left) / rect.width) * W;
    const idx = Math.max(0, Math.min(series.length - 1, Math.round(((relX - padL) / plotW) * (series.length - 1))));
    const d = series[idx];
    const cx = xAt(idx);
    cross.setAttribute("x1", cx.toFixed(1));
    cross.setAttribute("x2", cx.toFixed(1));
    cross.setAttribute("visibility", "visible");

    showTooltip(e.clientX, e.clientY, `
      <div style="font-weight:700;margin-bottom:4px">${d.date}</div>
      <div>基础体能 CTL: <strong style="color:#60a5fa">${d.ctl.toFixed(1)}</strong></div>
      <div>急性疲劳 ATL: <strong style="color:#fb923c">${d.atl.toFixed(1)}</strong></div>
      <div>负荷倾向 TSB: <strong style="color:#34d399">${d.tsb >= 0 ? "+" : ""}${d.tsb.toFixed(1)}</strong></div>
      <div style="color:#94a3b8;font-size:11px;margin-top:2px">当日负荷 TRIMP: ${d.trimp}</div>
    `);
  });

  zone.addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    hideTooltip();
  });
}

/* ==================== GENERIC TREND CHARTS FOR TAB 3 (VITALS) ==================== */
function renderGenericTrendChart(containerId, series, lines) {
  const wrap = $(containerId);
  if (!wrap || !series || !series.length) return;
  const W = 620, H = 210;
  const padL = 38, padR = 14, padT = 14, padB = 24;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  let vals = [];
  lines.forEach((ln) => {
    series.forEach((d) => {
      if (d[ln.key] != null) vals.push(Number(d[ln.key]));
    });
  });
  if (!vals.length) return;
  let minV = Math.min(...vals);
  let maxV = Math.max(...vals);
  const padV = Math.max(0.5, (maxV - minV) * 0.18);
  minV -= padV;
  maxV += padV;

  const xAt = (i) => padL + (i / Math.max(1, series.length - 1)) * plotW;
  const yAt = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;

  const gridSvg = [0, 0.5, 1].map((t) => {
    const val = minV + (maxV - minV) * t;
    return `
      <line x1="${padL}" y1="${yAt(val).toFixed(1)}" x2="${W - padR}" y2="${yAt(val).toFixed(1)}" stroke="var(--border-subtle)" stroke-width="1" />
      <text x="${padL - 6}" y="${yAt(val) + 3}" text-anchor="end" fill="var(--text-muted)" font-size="10">${val.toFixed(val > 80 ? 0 : 1)}</text>
    `;
  }).join("");

  const pathsSvg = lines.map((ln) => {
    const pts = series
      .map((d, i) => (d[ln.key] != null ? [xAt(i), yAt(Number(d[ln.key]))] : null))
      .filter(Boolean);
    if (!pts.length) return "";
    const dStr = pts.map((p, idx) => `${idx === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
    return `<path d="${dStr}" fill="none" stroke="${ln.color}" stroke-width="2.2" ${ln.dashed ? 'stroke-dasharray="4 3"' : ""} />`;
  }).join("");

  const xLabels = [0, Math.floor(series.length / 2), series.length - 1].map((i) =>
    `<text x="${xAt(i).toFixed(1)}" y="${H - 5}" text-anchor="middle" fill="var(--text-muted)" font-size="10">${series[i].label}</text>`
  ).join("");

  wrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="100%">
      ${gridSvg}
      ${pathsSvg}
      ${xLabels}
    </svg>
  `;
}

/* ==================== TOOLTIP HELPERS ==================== */
function showTooltip(clientX, clientY, html) {
  const tip = $("chartTooltip");
  tip.innerHTML = html;
  tip.classList.remove("hidden");
  const offset = 16;
  let left = clientX + offset;
  let top = clientY - 24;
  if (left + 190 > window.innerWidth) left = clientX - 185;
  if (top < 10) top = 12;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}

function hideTooltip() {
  $("chartTooltip").classList.add("hidden");
}

/* ==================== MASTER DASHBOARD RENDER ==================== */
function renderAll(data) {
  STATE.data = data;
  const { meta, overview, athletic, vitals_history, integration } = data;

  // Header
  $("brandTitle").textContent = `PULSE · ${meta.athlete_name}`;
  $("brandSubtitle").textContent = `最新健康日 ${meta.latest_health_date} · 数据截点 ${meta.data_cutoff} · 共 ${Number(meta.total_activities).toLocaleString()} 条活动`;
  $("syncStatusText").textContent = `已同步 ${meta.last_sync_clock}`;

  const modeBadge = $("dataModeBadge");
  if (meta.data_mode === "demo") {
    modeBadge.classList.remove("hidden");
    modeBadge.textContent = "演示基线 · 点击接入真实数据";
  } else {
    modeBadge.classList.add("hidden");
  }

  // ---- TAB 1: OVERVIEW ----
  // 1. Recovery Ring
  renderRingSvg("ringRecovery", {
    pct: overview.recovery.pct,
    displayVal: `${overview.recovery.pct}%`,
    subLabel: overview.recovery.state,
    colorStart: "#eab308",
    colorEnd: "#f59e0b",
    textColor: "#eab308",
  });
  $("recPrimaryMeta").textContent = `夜心率 ${overview.recovery.sleep_hr} bpm · HRV ${overview.recovery.hrv_ms} ms`;
  $("recSecondaryMeta").textContent = `较 14 天基线 ${overview.recovery.delta_sleep_hr}`;

  // 2. Sleep Ring
  renderRingSvg("ringSleep", {
    pct: overview.sleep.score,
    displayVal: `${overview.sleep.score}%`,
    subLabel: overview.sleep.duration_upper,
    colorStart: "#2563eb",
    colorEnd: "#6366f1",
    textColor: "#4f46e5",
  });
  $("sleepPrimaryMeta").textContent = overview.sleep.window;
  $("sleepSecondaryMeta").textContent = `效率 ${overview.sleep.efficiency}% · 深睡 ${overview.sleep.deep_min}m · REM ${overview.sleep.rem_min}m`;

  // 3. Strain Ring
  renderRingSvg("ringStrain", {
    pct: overview.strain.pct,
    displayVal: `${overview.strain.pct}%`,
    subLabel: "STRAIN",
    colorStart: "#f97316",
    colorEnd: "#ea580c",
    textColor: "#ea580c",
  });
  $("strainPrimaryMeta").textContent = `${Number(overview.strain.steps).toLocaleString()} 步 · ${overview.strain.active_kcal} kcal`;
  $("strainSecondaryMeta").textContent = `昨日锻炼 ${overview.strain.exercise_min} min · 今日已累计 ${overview.strain.today_pct}%`;

  // 4. Energy Bank
  $("energyPct").textContent = overview.energy_bank.pct;
  $("energyRhr").textContent = overview.energy_bank.rhr;
  $("energyVo2").textContent = overview.energy_bank.vo2max.toFixed(1);
  $("energyBarFill").style.width = `${overview.energy_bank.pct}%`;
  $("suggestRangeText").textContent = `${overview.energy_bank.suggest_lo}% - ${overview.energy_bank.suggest_hi}%`;
  $("suggestZoneFill").style.left = `${overview.energy_bank.suggest_lo}%`;
  $("suggestZoneFill").style.width = `${overview.energy_bank.suggest_hi - overview.energy_bank.suggest_lo}%`;
  $("suggestTodayTick").style.left = `${Math.max(3, Math.min(97, overview.energy_bank.today_pct))}%`;
  $("suggestAdviceText").textContent = overview.energy_bank.advice;

  // 5. Readiness Wide Card
  renderRingSvg("ringReadiness", {
    pct: overview.readiness.score,
    displayVal: `${overview.readiness.score}`,
    subLabel: "READY",
    size: 96,
    strokeWidth: 8.5,
    colorStart: "#14b8a6",
    colorEnd: "#0284c7",
    textColor: "#0284c7",
  });
  $("readinessSourceTag").textContent = overview.readiness.source_tag;
  $("readinessBadge").textContent = overview.readiness.badge;
  $("readinessRecHours").textContent = `${overview.readiness.recovery_hours} h`;
  $("readinessStateText").textContent = overview.readiness.state;
  $("readinessDesc").textContent = overview.readiness.description;
  renderContributors("overviewContributors", overview.readiness.contributors);

  // 6. Multi-Sport Index Wide Card
  renderRingSvg("ringFitness", {
    pct: overview.running_fitness.score,
    displayVal: `${overview.running_fitness.score}`,
    subLabel: "SPORT",
    size: 96,
    strokeWidth: 8.5,
    colorStart: "#0ea5e9",
    colorEnd: "#2563eb",
    textColor: "#2563eb",
  });
  $("fitnessEngineTag").textContent = overview.running_fitness.engine_tag;
  $("fitnessBadge").textContent = overview.running_fitness.badge;
  const rf = overview.running_fitness;
  $("fitnessMetaLine").innerHTML = `
    近6周 <strong>${rf.total_hours_6w} h</strong> (${rf.sessions_6w} 次)
    <span class="meta-gap">VDOT</span> <strong>${rf.effective_vdot.toFixed(1)}</strong>
    ${rf.cycling_ftp ? `<span class="meta-gap">FTP</span> <strong class="text-amber-dark">${rf.cycling_ftp}W</strong>` : ""}
  `;
  $("fitnessSummary").textContent = rf.summary;
  $("ovCtl").textContent = rf.ctl.toFixed(1);
  $("ovAtl").textContent = rf.atl.toFixed(1);
  $("ovTsb").textContent = rf.tsb;
  $("ovPredFm").textContent = rf.pred_fm;
  $("ovPred10k").textContent = rf.pred_10k;

  // 7. Health Monitor Vitals Radar
  $("vitalsWindowText").textContent = `基线窗口 ${overview.vitals_radar.window_nights} 晚`;
  $("vitalsRadarGrid").innerHTML = overview.vitals_radar.items.map((item) => {
    const pillCls = item.status_level === "normal" ? "pill-blue-soft" : "pill-amber-soft";
    return `
      <div class="vital-subcard">
        <div class="vital-head">
          <span class="vital-title">${item.title}</span>
          <span class="pill ${pillCls}">${item.status}</span>
        </div>
        <div class="vital-val-row">
          <span class="vital-val">${item.value}</span>
          <span class="vital-unit">${item.unit}</span>
        </div>
        <div class="baseline-slider">
          <div class="baseline-normal-zone"></div>
          <span class="baseline-tick-l"></span>
          <span class="baseline-tick-r"></span>
          <span class="baseline-dot" style="left: ${item.dot_pct}%"></span>
        </div>
        <div class="vital-foot">
          <span>基线 ${item.baseline}</span>
          <span class="vital-delta">${item.delta}</span>
        </div>
      </div>
    `;
  }).join("");

  // 8. Last Night Sleep Structure
  $("sleepStructTitle").textContent = `昨晚睡眠结构 (${meta.latest_health_date} 醒来)`;
  $("sleepEfficiencyMeta").textContent = `效率 ${overview.sleep.efficiency}% · 起身 ${overview.sleep.wake_up_min} min`;
  $("sleepBigDur").textContent = overview.sleep.duration_Display;
  $("sleepWindowPill").textContent = overview.sleep.window_arrow;
  $("stageDeep").textContent = `${overview.sleep.deep_min}m`;
  $("stageCore").textContent = `${overview.sleep.core_min}m`;
  $("stageRem").textContent = `${overview.sleep.rem_min}m`;
  $("stageAwake").textContent = `${overview.sleep.awake_min}m`;

  const sumStages = Math.max(1, overview.sleep.deep_min + overview.sleep.core_min + overview.sleep.rem_min + overview.sleep.awake_min);
  $("sleepStackedBar").innerHTML = `
    <div class="sleep-seg deep" style="width:${(overview.sleep.deep_min / sumStages * 100).toFixed(1)}%" title="深睡 ${overview.sleep.deep_min}m"></div>
    <div class="sleep-seg core" style="width:${(overview.sleep.core_min / sumStages * 100).toFixed(1)}%" title="核心 ${overview.sleep.core_min}m"></div>
    <div class="sleep-seg rem" style="width:${(overview.sleep.rem_min / sumStages * 100).toFixed(1)}%" title="REM ${overview.sleep.rem_min}m"></div>
    <div class="sleep-seg awake" style="width:${Math.max(1.8, overview.sleep.awake_min / sumStages * 100).toFixed(1)}%" title="清醒 ${overview.sleep.awake_min}m"></div>
  `;
  renderSleep14dChart(overview.sleep.history_14d);

  // 9. Weekly Training Calendar (Garmin Calendar + Completed)
  renderWeeklyCalendar(overview.training_calendar);

  // 10. Daily Sleep, Body Status & Intensity Advice + Weekly Analysis + Medical Checkup + Knee Tracker
  renderDailyBrief(overview.daily_brief);
  renderWeeklyAnalysis(overview.weekly_analysis);
  renderMedicalCheckup(overview.medical_checkup);
  renderInjuryTracker(overview.injury_tracker);

  // 11. Recent Technical Focus Cues & Body Composition Scale Trend
  renderTechFocus(overview.tech_focus);
  renderBodyComposition(overview.body_composition);

  // ---- TAB 2: ATHLETIC PERFORMANCE ----
  $("athReadyBadge").textContent = overview.readiness.badge;
  $("athReadyScore").textContent = overview.readiness.score;
  $("athReadyFoot").textContent = `预计恢复倒计时 ${overview.readiness.recovery_hours} h · ${overview.readiness.state}`;

  $("athFitBadge").textContent = overview.running_fitness.short_badge;
  $("athFitScore").textContent = overview.running_fitness.score;
  $("athFitPeakText").textContent = `vs 巅峰 ${overview.running_fitness.peak_score}`;
  $("athFitFoot").textContent = `近6周 ${rf.total_hours_6w}h (${rf.sessions_6w}次) · 跑/骑/游/力综合`;

  const tc = athletic.top_cards;
  $("athVo2Badge").textContent = tc.vo2max_percentile;
  if (tc.dual_watch) {
    $("athVo2Title").textContent = "双表 VO₂max & 乳酸阈";
    $("athVo2Aw").textContent = tc.vo2max_aw.toFixed(1);
    $("athVo2Unit").textContent = "AW";
    $("athVo2Foot").textContent = `Garmin ${tc.vo2max_garmin.toFixed(1)} · LTHR ${tc.lthr_bpm} / ${tc.lt_pace}`;
  } else {
    $("athVo2Title").textContent = "Garmin VO₂max & 生理阈值";
    $("athVo2Aw").textContent = tc.vo2max_garmin.toFixed(1);
    $("athVo2Unit").textContent = tc.vo2max_cycling ? `跑 · 骑 ${tc.vo2max_cycling.toFixed(1)}` : "Garmin";
    const ftpTxt = tc.cycling_ftp
      ? ` · FTP ${tc.cycling_ftp}W${tc.strava_ftp && tc.strava_ftp !== tc.cycling_ftp ? ` (Strava ${tc.strava_ftp}W)` : ""}`
      : "";
    $("athVo2Foot").textContent = `LTHR ${tc.lthr_bpm} / ${tc.lt_pace}${ftpTxt}`;
  }

  $("athStrBadge").textContent = `目标 ${tc.strength_28d_target} 次`;
  $("athStrCount").textContent = tc.strength_28d_count;
  $("athStrUnit").textContent = `次 / ${tc.strength_28d_min || 0} min`;
  $("athStrFoot").textContent = tc.strength_28d_gap > 0
    ? `缺口 ${tc.strength_28d_gap} 次 · 建议每周补 1-2 次核心与下肢力量`
    : "已达标 · 核心与下肢稳定性良好";

  render4dRadar(athletic.radar_4d);
  renderReadiness28dChart(athletic.readiness_28d);
  renderContributors("athleticContributors", overview.readiness.contributors);

  $("pmcHeadCtl").textContent = overview.running_fitness.ctl.toFixed(1);
  $("pmcHeadAtl").textContent = overview.running_fitness.atl.toFixed(1);
  $("pmcHeadTsb").textContent = overview.running_fitness.tsb;
  renderPmc90dChart(athletic.pmc_90d);

  $("racePredTitle").textContent = `实时比赛成绩预测 (有效 VDOT ${overview.running_fitness.effective_vdot.toFixed(1)})`;
  const raceCardSub = $("racePredTitle")?.closest(".card")?.querySelector(".muted-meta");
  if (raceCardSub && athletic.race_pred_basis) {
    raceCardSub.textContent = athletic.race_pred_basis;
  }
  $("racePredictionsGrid").innerHTML = athletic.race_predictions.map((r) => `
    <div class="race-card">
      <div class="race-dist-label">${r.label}</div>
      <div class="race-pred-time">${r.predicted_time}</div>
      <div class="race-pace">均配 ${r.pace}${r.garmin_pred ? ` · Garmin ${r.garmin_pred}` : ""}</div>
      <div class="race-pb-row">
        <span>${r.pb_label || "历史 PB"}</span>
        <strong>${r.pb}</strong>
      </div>
    </div>
  `).join("");

  // ---- TAB 3: VITALS & RECOVERY ----
  renderGenericTrendChart("vitalsHrvChart", vitals_history, [{ key: "hrv_ms", color: "#10b981" }]);
  renderGenericTrendChart("vitalsHrChart", vitals_history, [
    { key: "rhr", color: "#0284c7" },
    { key: "sleep_hr", color: "#6366f1", dashed: true },
  ]);
  if (overview.vitals_radar.has_wrist_temp) {
    $("vitalsThirdTitle").textContent = "睡眠腕温变化趋势 (Apple Watch / Garmin)";
    $("vitalsThirdUnit").textContent = "单位: °C";
    renderGenericTrendChart("vitalsTempChart", vitals_history, [{ key: "wrist_temp_c", color: "#ea580c" }]);
  } else {
    $("vitalsThirdTitle").textContent = "夜间睡眠压力趋势 (Garmin)";
    $("vitalsThirdUnit").textContent = "单位: /100 (越低越放松)";
    renderGenericTrendChart("vitalsTempChart", vitals_history, [{ key: "sleep_stress", color: "#ea580c" }]);
  }
  renderGenericTrendChart("vitalsSpo2Chart", vitals_history, [
    { key: "spo2_pct", color: "#4f46e5" },
    { key: "body_battery", color: "#10b981", dashed: true },
  ]);

  // ---- TAB 3.5: LONGEVITY 150 ----
  renderLongevity(data);

  // ---- TAB 4: ACTIVITIES ----
  renderActivitiesTable();

  // ---- TAB 5: PROFILE & DATA HUB ----
  renderDataHubStatus(meta, integration);
}

/* ==================== BODY COMPOSITION & SCALE TREND RENDERER ==================== */
let ACTIVE_BC_METRIC = "weight_kg";

function renderBodyComposition(bc) {
  const kpiWrap = $("bodyCompKpis");
  const chartWrap = $("bodyCompChart");
  const footWrap = $("bodyCompFoot");
  const pill = $("bcTopPill");
  const metaEl = $("bcMeasuredMeta");
  if (!kpiWrap || !chartWrap || !bc) return;

  const latest = bc.latest;
  const hist = bc.history || [];
  const deltas = bc.deltas || {};

  if (!latest) {
    kpiWrap.innerHTML = `<div class="muted-meta">暂无体脂秤记录，点击右上角「+ 记录称重」添加首次数据。</div>`;
    chartWrap.innerHTML = "";
    return;
  }

  pill.textContent = `${latest.body_score ? `得分 ${latest.body_score} 分` : "体脂监测"}${bc.w_per_kg ? ` · 功体比 ${bc.w_per_kg} W/kg` : ""}`;
  if (metaEl) metaEl.textContent = `最新称重 ${latest.measured_at || latest.date} · 共 ${hist.length} 次记录`;

  const fmtDelta = (v, unit = "") => (v == null ? "" : ` (${v > 0 ? "+" : ""}${v}${unit})`);
  const viscWarn = (latest.visceral_fat || 0) >= 9.0;

  kpiWrap.innerHTML = `
    <div class="bc-kpi-box">
      <div class="bc-kpi-label"><span>体重</span><span>BMI ${latest.bmi ?? "--"}</span></div>
      <div class="bc-kpi-val">${latest.weight_kg}<small>kg</small></div>
      <div class="bc-kpi-sub">去脂 ${latest.lean_mass_kg ?? "--"}kg${fmtDelta(deltas.weight_kg)}</div>
    </div>
    <div class="bc-kpi-box">
      <div class="bc-kpi-label"><span>体脂率</span><span>标准</span></div>
      <div class="bc-kpi-val text-sky">${latest.body_fat_pct ?? "--"}<small>%</small></div>
      <div class="bc-kpi-sub">同龄均 20.3%${fmtDelta(deltas.body_fat_pct, "%")}</div>
    </div>
    <div class="bc-kpi-box">
      <div class="bc-kpi-label"><span>骨骼肌</span><span>SMI ${latest.smi ?? "--"}</span></div>
      <div class="bc-kpi-val text-emerald">${latest.skeletal_muscle_kg ?? "--"}<small>kg</small></div>
      <div class="bc-kpi-sub">身体年龄 ${latest.body_age ?? "--"}岁${fmtDelta(deltas.skeletal_muscle_kg)}</div>
    </div>
    <div class="bc-kpi-box">
      <div class="bc-kpi-label"><span>内脏脂肪</span><span>${viscWarn ? "临界" : "标准"}</span></div>
      <div class="bc-kpi-val ${viscWarn ? "text-orange" : ""}">${latest.visceral_fat ?? "--"}<small>级</small></div>
      <div class="bc-kpi-sub ${viscWarn ? "warn" : ""}">${viscWarn ? "略高于均 8.1 · 加强腰腹" : "健康标准区间"}</div>
    </div>
  `;

  // Render SVG Trend Chart for selected metric
  const cfgMap = {
    weight_kg: { label: "体重", unit: "kg", color: "#2563eb", ref: 69.0, refLabel: "目标 69kg" },
    body_fat_pct: { label: "体脂率", unit: "%", color: "#0284c7", ref: 16.0, refLabel: "参考 16%" },
    skeletal_muscle_kg: { label: "骨骼肌", unit: "kg", color: "#10b981", ref: 31.5, refLabel: "目标 31.5kg" },
    visceral_fat: { label: "内脏脂肪", unit: "级", color: "#ea580c", ref: 8.0, refLabel: "理想 ≤8.0" },
  };
  const cfg = cfgMap[ACTIVE_BC_METRIC] || cfgMap.weight_kg;
  const ptsData = hist.filter((d) => d[ACTIVE_BC_METRIC] != null);

  const W = 580, H = 112;
  const padL = 36, padR = 16, padT = 14, padB = 22;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const vals = ptsData.map((d) => Number(d[ACTIVE_BC_METRIC]));
  vals.push(cfg.ref);
  let minV = Math.min(...vals);
  let maxV = Math.max(...vals);
  const spread = Math.max(1.5, (maxV - minV) * 0.35);
  minV -= spread;
  maxV += spread;

  const xAt = (i) => ptsData.length === 1 ? padL + plotW * 0.5 : padL + (i / (ptsData.length - 1)) * plotW;
  const yAt = (v) => padT + plotH - ((v - minV) / (maxV - minV)) * plotH;
  const yRef = yAt(cfg.ref);

  const coords = ptsData.map((d, i) => [xAt(i), yAt(Number(d[ACTIVE_BC_METRIC])), d]);
  const lineD = coords.length >= 2
    ? coords.map((c, i) => `${i === 0 ? "M" : "L"}${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(" ")
    : "";
  const areaD = coords.length >= 2
    ? `${lineD} L${coords[coords.length - 1][0].toFixed(1)},${padT + plotH} L${coords[0][0].toFixed(1)},${padT + plotH} Z`
    : "";

  const yTicks = [minV + spread * 0.3, (minV + maxV) / 2, maxV - spread * 0.3].map((v) => `
    <line x1="${padL}" y1="${yAt(v).toFixed(1)}" x2="${W - padR}" y2="${yAt(v).toFixed(1)}" stroke="var(--border-subtle)" stroke-width="1" />
    <text x="${padL - 6}" y="${yAt(v) + 3}" text-anchor="end" fill="var(--text-muted)" font-size="9.5">${v.toFixed(1)}</text>
  `).join("");

  const dotsSvg = coords.map(([cx, cy, d], idx) => `
    <circle class="bc-pt-dot" data-idx="${idx}" cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="4.5" fill="${cfg.color}" stroke="#ffffff" stroke-width="1.8" style="cursor:pointer" />
    <text x="${cx.toFixed(1)}" y="${(cy - 9).toFixed(1)}" text-anchor="middle" fill="var(--text-main)" font-size="10" font-weight="700">${d[ACTIVE_BC_METRIC]}${cfg.unit}</text>
    <text x="${cx.toFixed(1)}" y="${H - 5}" text-anchor="middle" fill="var(--text-muted)" font-size="9.5">${d.label}</text>
  `).join("");

  chartWrap.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" width="100%" height="100%">
      ${yTicks}
      <line x1="${padL}" y1="${yRef.toFixed(1)}" x2="${W - padR}" y2="${yRef.toFixed(1)}" stroke="${cfg.color}" stroke-width="1" stroke-dasharray="4 3" opacity="0.65" />
      <text x="${W - padR - 2}" y="${(yRef - 4).toFixed(1)}" text-anchor="end" fill="${cfg.color}" font-size="9.5" font-weight="600">${cfg.refLabel}</text>
      ${areaD ? `<path d="${areaD}" fill="${cfg.color}" opacity="0.1" />` : ""}
      ${lineD ? `<path d="${lineD}" fill="none" stroke="${cfg.color}" stroke-width="2.2" />` : ""}
      ${dotsSvg}
    </svg>
  `;

  chartWrap.querySelectorAll(".bc-pt-dot").forEach((dot) => {
    dot.addEventListener("mousemove", (e) => {
      const item = ptsData[Number(dot.dataset.idx)];
      showTooltip(e.clientX, e.clientY, `
        <div style="font-weight:700;margin-bottom:3px">${item.measured_at || item.date}</div>
        <div>体重: <strong>${item.weight_kg} kg</strong> · 体脂: <strong>${item.body_fat_pct ?? "--"}%</strong></div>
        <div>骨骼肌: <strong>${item.skeletal_muscle_kg ?? "--"} kg</strong> · 内脏脂肪: <strong>${item.visceral_fat ?? "--"} 级</strong></div>
        ${item.note ? `<div style="color:#94a3b8;font-size:11px;margin-top:2px">${item.note}</div>` : ""}
      `);
    });
    dot.addEventListener("mouseleave", hideTooltip);
  });

  const seg = latest.seg || {};
  const segTxt = seg.trunk_muscle
    ? `节段骨骼肌: 左/右上肢 <strong>${seg.left_arm_muscle}/${seg.right_arm_muscle}kg</strong> · 躯干 <strong>${seg.trunk_muscle}kg(偏低·强腰腹)</strong> · 左/右下肢 <strong>${seg.left_leg_muscle}/${seg.right_leg_muscle}kg</strong>`
    : (latest.note || "后续每次贴入体脂秤截图或点击「+ 记录称重」即自动连线绘制趋势变化");
  footWrap.innerHTML = `
    <span>${segTxt}</span>
    <span>BMR <strong>${latest.bmr_kcal ?? "--"}</strong> kcal · 水分 <strong>${latest.water_pct ?? "--"}%</strong></span>
  `;
}

/* ==================== RECENT TECHNICAL FOCUS RENDERER ==================== */
let ACTIVE_TECH_ID = null;
let SHOW_TECH_EXTRA = false;

function renderTechFocus(list) {
  const tabsWrap = $("techFocusTabs");
  const contentWrap = $("techFocusContent");
  const extraBtn = $("btnToggleTechExtra");
  if (!tabsWrap || !contentWrap) return;

  const notes = list || [];
  if (!notes.length) {
    tabsWrap.innerHTML = "";
    contentWrap.innerHTML = `<div class="muted-meta">暂无专项技术重点，点击右上角「+ 新增专项重点」添加。</div>`;
    return;
  }

  let active = notes.find((n) => n.id === ACTIVE_TECH_ID) || notes[0];
  ACTIVE_TECH_ID = active.id;

  tabsWrap.innerHTML = notes.map((n) => `
    <button class="filter-pill ${n.id === active.id ? "active" : ""}" data-tf-id="${n.id}" style="padding:3px 11px;font-size:11.5px">
      ${n.sport_label} · ${n.title}
    </button>
  `).join("");

  tabsWrap.querySelectorAll("[data-tf-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      ACTIVE_TECH_ID = btn.dataset.tfId;
      renderTechFocus(notes);
    });
  });

  const sections = active.sections || [];
  const coreSecs = sections.filter((s) => !s.is_extra);
  const extraSecs = sections.filter((s) => s.is_extra);

  if (extraBtn) {
    extraBtn.classList.toggle("hidden", extraSecs.length === 0);
    extraBtn.textContent = SHOW_TECH_EXTRA ? "收起补充建议与原始口述" : "展开补充建议与原始口述";
  }

  const renderSec = (sec) => {
    const badgeCls = sec.is_extra ? "pill-indigo-soft" : "pill-blue-soft";
    const bodyHtml = sec.raw_text
      ? `<blockquote class="tech-raw-quote">${sec.raw_text}</blockquote>`
      : `<div class="tech-points-list">${(sec.items || []).map((it) => `
          <div class="tech-point-item">
            <span class="tech-point-head">${it.head}：</span><span>${it.body}</span>
          </div>
        `).join("")}</div>`;

    return `
      <div class="tech-sec-box ${sec.is_extra ? "is-extra-sec" : ""}">
        <div class="tech-sec-head">
          <span class="tech-sec-title">${sec.title}</span>
          ${sec.badge ? `<span class="pill ${badgeCls}">${sec.badge}</span>` : ""}
        </div>
        ${sec.subtitle ? `<div class="tech-sec-sub">${sec.subtitle}</div>` : ""}
        ${bodyHtml}
      </div>
    `;
  };

  contentWrap.innerHTML = `
    <div class="tech-mantra-bar">${active.mantra_html}</div>
    <div class="tech-sections-grid">
      ${coreSecs.map(renderSec).join("")}
    </div>
    ${SHOW_TECH_EXTRA && extraSecs.length ? `<div class="tech-sections-grid mt-10" style="margin-top:10px">${extraSecs.map(renderSec).join("")}</div>` : ""}
  `;
}

/* ==================== BILATERAL KNEE & INJURY TRACKER RENDERER ==================== */
function buildPainDots(pain) {
  const p = Math.max(0, Math.min(10, Number(pain) || 0));
  let html = "";
  for (let i = 1; i <= 10; i++) {
    let cls = "";
    if (i <= p) cls = p <= 2 ? "on-low" : p <= 4 ? "on-mid" : "on-high";
    html += `<span class="pain-seg ${cls}"></span>`;
  }
  return `<span class="pain-dots">${html}</span>`;
}

function renderDailyBrief(brief) {
  const box = $("dailyBriefBody");
  const pill = $("briefIntensityPill");
  const titleEl = $("briefCardTitle");
  const slpBox = $("sleepAnalysisBody");
  const slpPill = $("sleepAnalysisPill");
  if (!box || !brief) return;

  if (titleEl && brief.card_title) {
    titleEl.textContent = brief.card_title;
  }

  const pCls = brief.intensity_level === "green"
    ? "pill-green-soft"
    : brief.intensity_level === "red"
      ? "pill-red-soft"
      : "pill-amber-soft";
  pill.className = `pill ${pCls}`;
  pill.textContent = brief.intensity_tag || "训练建议";

  const medNoteHtml = brief.medical_note
    ? `<div class="brief-medical-note"><strong>🩺 体检基线联动：</strong>${brief.medical_note}</div>`
    : "";

  if (brief.mode === "completed_review" && (brief.completed_reviews || []).length > 0) {
    const itemsHtml = brief.completed_reviews.map((r, i) => `
      <div class="completed-review-item">
        <div class="cr-head">
          <span>${r.icon} ${i + 1}. ${r.name}</span>
          <span class="pill pill-green-soft" style="font-size:10px;padding:1px 7px">${r.source}</span>
        </div>
        <div class="cr-metrics">${r.metrics}</div>
        <div class="cr-comment">${r.comment}</div>
      </div>
    `).join("");

    box.innerHTML = `
      <div class="completed-review-list">${itemsHtml}</div>
      <div class="brief-advice-box lvl-${brief.intensity_level || "green"}">
        <strong>综合点评与晚间恢复：</strong>${brief.intensity_advice}
      </div>
      ${medNoteHtml}
    `;
  } else {
    box.innerHTML = `
      <div class="brief-line"><strong>身体恢复状态：</strong>${brief.body_summary}</div>
      <div class="brief-advice-box lvl-${brief.intensity_level || "amber"}">
        <strong>今日训练强度建议：</strong>${brief.intensity_advice}
      </div>
      ${medNoteHtml}
    `;
  }

  if (slpBox && slpPill) {
    const sCls = brief.sleep_level === "green"
      ? "pill-green-soft"
      : brief.sleep_level === "red"
        ? "pill-red-soft"
        : "pill-amber-soft";
    slpPill.className = `pill ${sCls}`;
    slpPill.textContent = brief.sleep_tag || "睡眠评估";

    slpBox.innerHTML = `
      <div class="brief-line"><strong>睡眠时长与效率：</strong>${brief.sleep_headline || ""}<br/><strong>分期结构质量：</strong>${brief.sleep_stage_note || ""}</div>
      <div class="brief-advice-box lvl-indigo">
        <strong>夜间自主神经指标：</strong>${brief.sleep_autonomic_note || ""}
      </div>
    `;
  }
}

function renderWeeklyAnalysis(wa) {
  const el = $("weeklyAnalysisSection");
  if (!el) return;
  const weeks = wa?.weeks || [];
  if (!weeks.length) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");

  if (!STATE.selectedWeekKey || !weeks.some((w) => w.week_key === STATE.selectedWeekKey)) {
    STATE.selectedWeekKey = wa.default_week_key || weeks[0].week_key;
  }
  const wk = weeks.find((w) => w.week_key === STATE.selectedWeekKey) || weeks[0];
  const badgeCls = wk.badge_level === "green"
    ? "pill-green-soft"
    : wk.badge_level === "amber"
      ? "pill-amber-soft"
      : wk.badge_level === "red"
        ? "pill-red-soft"
        : "pill-blue-soft";

  const spColors = {
    cycling: "#0284c7",
    running: "#10b981",
    swimming: "#6366f1",
    strength: "#f59e0b",
  };

  const tabsHtml = weeks.map((w) => `
    <button class="filter-pill ${w.week_key === wk.week_key ? "active" : ""}" data-wa-week="${w.week_key}" style="padding:3px 10px;font-size:11.5px">${w.tab_label}</button>
  `).join("");

  const kpisHtml = (wk.kpis || []).map((k) => `
    <div class="wa-kpi-box">
      <div class="wa-kpi-label">${k.label}</div>
      <div class="wa-kpi-val">${k.val}</div>
      <div class="wa-kpi-sub">${k.sub}</div>
    </div>
  `).join("");

  const barSegs = (wk.structure || []).filter((s) => s.pct > 0).map((s) => `
    <div style="width:${s.pct}%;background:${spColors[s.key] || "#94a3b8"}" title="${s.sport} ${s.pct}%"></div>
  `).join("");

  const structRows = (wk.structure || []).map((s) => `
    <div class="wa-struct-row">
      <span><i class="dot" style="background:${spColors[s.key] || "#94a3b8"};display:inline-block;margin-right:6px"></i>${s.icon} ${s.sport}</span>
      <span class="muted-meta">${s.sessions}次 · ${s.duration} · ${s.distance}</span>
      <strong>${s.pct}% <small style="font-weight:400;color:var(--text-muted)">(${s.load})</small></strong>
    </div>
  `).join("");

  const dailyRowsHtml = (wk.daily_rows || []).map((r) => `
    <tr${r.is_today ? ' style="background:rgba(2,132,199,0.08);font-weight:600"' : ""}>
      <td>${r.day}</td>
      <td>${r.sleep}</td>
      <td>${r.hrv} / ${r.rhr}</td>
      <td>${r.train}</td>
      <td>${r.load}</td>
    </tr>
  `).join("");

  const insightsHtml = (wk.insights || []).map((txt) => {
    const parts = txt.split("：");
    const lead = parts.length > 1 ? `<strong>${parts[0]}：</strong>${parts.slice(1).join("：")}` : txt;
    return `<div class="wa-insight-item">${lead}</div>`;
  }).join("");

  const planHtml = (wk.plan_items || []).length
    ? `
      <details class="wa-plan-details">
        <summary>展开本周课表执行明细（${wk.plan_items.length} 节）</summary>
        <div class="wa-plan-list">
          ${wk.plan_items.map((p) => `
            <div class="wa-plan-chip">
              <span>${p.status}</span> · <strong>${p.date} ${p.title}</strong>
              <span class="muted-meta"> (${p.meta})</span>
            </div>
          `).join("")}
        </div>
      </details>
    `
    : "";

  el.innerHTML = `
    <div class="card-head-between mb-10" style="flex-wrap:wrap;gap:10px">
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
        <div class="section-label">
          <span class="dot dot-indigo"></span>
          <span>周报分析 · PULSE 智能复盘</span>
        </div>
        <div class="filter-pills">${tabsHtml}</div>
      </div>
      <span class="pill ${badgeCls}">${wk.badge_text}</span>
    </div>
    <p class="wa-headline">${wk.headline}</p>
    <div class="wa-kpi-grid">${kpisHtml}</div>
    <div class="wa-split-grid">
      <div class="wa-panel">
        <div class="wa-panel-title">四项负荷结构 (TRIMP 占比)</div>
        <div class="wa-stacked-bar">${barSegs || '<div style="width:100%;background:var(--border-subtle)"></div>'}</div>
        <div class="wa-struct-list">${structRows}</div>
        ${planHtml}
      </div>
      <div class="wa-panel" style="overflow-x:auto">
        <div class="wa-panel-title">7 日恢复与训练矩阵</div>
        <table class="wa-daily-table">
          <thead>
            <tr><th>日期</th><th>睡眠</th><th>HRV/RHR</th><th>训练</th><th>TRIMP</th></tr>
          </thead>
          <tbody>${dailyRowsHtml}</tbody>
        </table>
      </div>
    </div>
    <div class="wa-insights-grid">${insightsHtml}</div>
  `;

  el.querySelectorAll("[data-wa-week]").forEach((btn) => {
    btn.addEventListener("click", () => {
      STATE.selectedWeekKey = btn.dataset.waWeek;
      renderWeeklyAnalysis(wa);
    });
  });
}

function renderMedicalCheckup(mc) {
  const el = $("medicalCheckupSection");
  if (!el) return;
  if (!mc || !mc.exam_date) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");

  const badgeCls = mc.summary_level === "red"
    ? "pill-red-soft"
    : mc.summary_level === "green"
      ? "pill-green-soft"
      : "pill-amber-soft";

  const metricsHtml = (mc.key_metrics || []).map((m) => `
    <div class="mc-metric-tile status-${m.status || "good"}">
      <div class="mc-metric-label">${m.label}</div>
      <div class="mc-metric-val">${m.val}</div>
      <div class="mc-metric-sub">${m.sub}</div>
    </div>
  `).join("");

  const followupsHtml = (mc.followups || []).map((f) => {
    const pCls = f.level === "red"
      ? "pill-red-soft"
      : f.level === "amber"
        ? "pill-amber-soft"
        : f.level === "green"
          ? "pill-green-soft"
          : "pill-blue-soft";
    return `
      <div class="mc-followup-item">
        <div class="mc-followup-head">
          <strong>${f.title}</strong>
          <span class="pill ${pCls}" style="font-size:10.5px;padding:1px 8px">${f.priority}</span>
        </div>
        <div>${f.action}</div>
      </div>
    `;
  }).join("");

  const guardrailsHtml = (mc.training_guardrails || []).map((g) => {
    const pCls = g.level === "amber"
      ? "pill-amber-soft"
      : g.level === "green"
        ? "pill-green-soft"
        : "pill-blue-soft";
    return `
      <div class="mc-guard-item">
        <div class="mc-followup-head">
          <span class="pill ${pCls}" style="font-size:10.5px;padding:1px 8px">${g.tag}</span>
        </div>
        <div>${g.text}</div>
      </div>
    `;
  }).join("");

  el.innerHTML = `
    <div class="card-head-between mb-10" style="flex-wrap:wrap;gap:8px">
      <div class="section-label">
        <span class="dot dot-red" style="background:#ef4444"></span>
        <span>全面体检健康档案 · ${mc.exam_date}（${mc.institution || "体检中心"}）</span>
      </div>
      <span class="pill ${badgeCls}">${mc.summary_badge || "已同步基线"}</span>
    </div>
    <p class="mc-summary">${mc.summary_text || ""}</p>
    <div class="mc-metrics-grid">${metricsHtml}</div>
    <div class="mc-two-col">
      <div>
        <div class="wa-panel-title">📋 分级就医与随访清单</div>
        <div class="mc-list">${followupsHtml}</div>
      </div>
      <div>
        <div class="wa-panel-title">🏋️ 基于体检报告的日常训练护栏（已联动每日建议）</div>
        <div class="mc-list">${guardrailsHtml}</div>
      </div>
    </div>
  `;
}

function renderInjuryTracker(tracker) {
  const grid = $("injuryCardsGrid");
  const pill = $("injuryVerdictPill");
  if (!grid || !tracker) return;

  const lk = tracker.left_knee || {};
  const rk = tracker.right_knee || {};
  const log = tracker.latest_log || {};
  const bio = tracker.biomechanics || {};

  const pillMap = {
    green: "pill-green-soft",
    amber: "pill-amber-soft",
    red: "pill-red-soft",
  };
  pill.className = `pill ${pillMap[bio.verdict_level] || "pill-blue-soft"}`;
  pill.textContent = bio.verdict || "冲击平稳";

  const shortKnee = (k, painVal, shortName) => `
    <div class="knee-mini-tile sev-${k.severity || "amber"}">
      <div class="knee-mini-top">
        <span>🦵 ${shortName}</span>
        <span class="knee-mini-pain">痛感 ${painVal ?? 0}/10</span>
      </div>
      <div class="knee-mini-desc">${k.status_tag || k.diagnosis_text || "观察保护中"}</div>
    </div>
  `;

  grid.innerHTML = `
    <div class="injury-knees-two">
      ${shortKnee(rk, log.right_pain, rk.part_name || "右膝关节")}
      ${shortKnee(lk, log.left_pain, lk.part_name || "左膝关节")}
    </div>
    <div class="injury-half-foot">
      <span>7d跑 <strong>${bio.run_km_7d ?? 0}km</strong> (${bio.run_spike_ratio ?? 0}x) · 游/骑无冲击 <strong class="text-emerald">${bio.low_impact_pct ?? 0}%</strong> · 积液/晨僵 <strong>${log.swelling || "无"}/${log.stiffness || "无"}</strong></span>
      <span>护栏: 跑一休一178+步频 · 骑90rpm+ · 禁蛙泳腿 · 半蹲≤70°</span>
    </div>
  `;

  if ($("injLeftPain")) $("injLeftPain").value = log.left_pain ?? 2;
  if ($("injRightPain")) $("injRightPain").value = log.right_pain ?? 2;
  if ($("injSwelling")) $("injSwelling").value = log.swelling || "无";
  if ($("injStiffness")) $("injStiffness").value = log.stiffness || "无";
  if ($("injRehabDone")) $("injRehabDone").checked = Boolean(log.rehab_done);
  if ($("injNote") && !$("injNote").value) $("injNote").value = log.note || "";
  if ($("mriLeftTag") && !$("mriLeftTag").value) $("mriLeftTag").value = lk.status_tag || "";
  if ($("mriLeftDiag") && !$("mriLeftDiag").value) $("mriLeftDiag").value = lk.diagnosis_text || "";
  if ($("mriRightTag") && !$("mriRightTag").value) $("mriRightTag").value = rk.status_tag || "";
  if ($("mriRightDiag") && !$("mriRightDiag").value) $("mriRightDiag").value = rk.diagnosis_text || "";
}

/* ==================== WEEKLY TRAINING CALENDAR & DETAILED TODAY WORKOUT ==================== */
let SELECTED_PLAN_ID = null;

function summarizeWorkoutText(plan) {
  const steps = plan.steps || [];
  if (!steps.length) {
    return plan.description || plan.steps_summary || "按计划完成目标强度训练。";
  }
  const lines = [];
  steps.forEach((st) => {
    if (st.kind === "repeat") {
      const ch = (st.children || []).map((c) => {
        const t = c.target_label ? ` ${c.target_label}` : (c.description ? ` ${c.description}` : "");
        return `${c.duration_label}${t}`;
      }).join(" + ");
      lines.push(`${st.phase} (${ch})`);
    } else if (st.phase_key !== "rest" && st.phase_key !== "recovery" && st.phase_key !== "cooldown") {
      const t = st.target_label ? ` ${st.target_label}` : (st.description ? ` ${st.description}` : "");
      lines.push(`${st.duration_label}${t}`);
    }
  });
  const compact = lines.slice(0, 5).join("；") + (lines.length > 5 ? " 等。" : "。");
  return plan.description ? `${plan.description} — ${compact}` : compact;
}

function renderDetailedWorkout(cal, overview) {
  const box = $("todayWorkoutDetail");
  const heading = $("todayCardHeading");
  const pill = $("calNextUpPill");
  if (!box || !cal) return;

  const allPlans = [];
  (cal.week_days || []).forEach((d) => {
    (d.planned || []).forEach((pw) => allPlans.push({ ...pw, weekday: d.weekday, dayLabel: d.label }));
  });
  (cal.upcoming || []).forEach((pw) => {
    if (!allPlans.find((x) => x.id === pw.id)) {
      allPlans.push({ ...pw, weekday: "", dayLabel: pw.date.slice(5) });
    }
  });

  const todayPlans = cal.today_workouts || [];
  const todayDone = cal.today_completed || [];
  let activePlan = allPlans.find((p) => p.id === SELECTED_PLAN_ID);
  if (!activePlan) {
    activePlan = todayPlans[0] || (cal.upcoming || [])[0] || allPlans[allPlans.length - 1] || null;
    if (activePlan) SELECTED_PLAN_ID = activePlan.id;
  }

  const catIcon = { running: "🏃", trail: "⛰️", cycling: "🚴", swimming: "🏊", strength: "🏋️" };
  const catName = { running: "跑步", trail: "越野", cycling: "骑行", swimming: "游泳", strength: "力量" };

  // Build multi-sport completed badges for Today (supports 1, 2, 3+ workouts!)
  const doneHtml = todayDone.length
    ? `<div class="today-done-list">${todayDone.map((a) => {
        const ic = catIcon[a.category] || "🏅";
        const dist = a.category === "swimming" && a.distance_km > 0
          ? `${Math.round(a.distance_km * 1000)}m`
          : (a.distance_km > 0 ? `${a.distance_km}km` : "");
        const meta = [dist, a.duration_label].filter(Boolean).join(" · ");
        return `
          <div class="today-done-chip">
            <span><strong>✓ ${ic} ${a.name}</strong></span>
            <span class="today-done-meta">${meta}</span>
          </div>
        `;
      }).join("")}</div>`
    : "";

  if (!activePlan && !todayDone.length) {
    heading.textContent = "今日课表";
    pill.textContent = `${cal.today_weekday || ""} ${cal.today.slice(5)}`;
    box.innerHTML = `
      <div class="today-compact-title">休息 / 主动恢复日</div>
      <div class="today-compact-text">今日暂无计划课表，建议轻松活动或补充睡眠。</div>
    `;
    return;
  }

  const isToday = activePlan && activePlan.date === cal.today;
  if (todayDone.length > 0 && (!activePlan || isToday)) {
    heading.textContent = `今日课表 · 已完成 ${todayDone.length} 项`;
    pill.textContent = `今天 ${cal.today.slice(5)}`;
  } else {
    heading.textContent = isToday ? "今日课表" : "下节 / 选中课表";
    pill.textContent = isToday
      ? `今天 ${cal.today.slice(5)}`
      : `${activePlan.weekday || ""} ${activePlan.date.slice(5)}`;
  }

  let planHtml = "";
  if (activePlan) {
    const icon = catIcon[activePlan.category] || "📋";
    const cName = catName[activePlan.category] || activePlan.sport_type || "训练";
    const metaBits = [cName];
    if (activePlan.duration_label) metaBits.push(activePlan.duration_label);
    if (activePlan.distance_km) metaBits.push(`${activePlan.distance_km} km`);
    if (activePlan.steps_count) metaBits.push(`${activePlan.steps_count} 步`);
    const restLine = !todayPlans.length && !todayDone.length
      ? `<div class="today-rest-note">今日 (${cal.today_weekday} ${cal.today.slice(5)}) 为休息恢复日 · 预告下一节：</div>`
      : "";
    planHtml = `
      ${restLine}
      <div class="today-compact-title">${icon} ${activePlan.title}</div>
      <div class="today-compact-meta">${metaBits.join(" · ")}</div>
      <div class="today-compact-text">${summarizeWorkoutText(activePlan)}</div>
    `;
  }

  box.innerHTML = `${doneHtml}${planHtml}`;
}

function renderWeeklyCalendar(cal) {
  const grid = $("weeklyCalendarGrid");
  if (!grid || !cal) return;

  const days = cal.week_days || [];
  if (days.length === 7 && $("weekRangeMeta")) {
    $("weekRangeMeta").textContent = `${days[0].label} – ${days[6].label} · 点击计划课表切换左侧文字`;
  }

  renderDetailedWorkout(cal, STATE.data?.overview);

  const catIcon = {
    running: "🏃",
    trail: "⛰️",
    cycling: "🚴",
    swimming: "🏊",
    strength: "🏋️",
  };

  grid.innerHTML = days.map((day) => {
    const cards = [];
    (day.planned || []).forEach((pw) => {
      const icon = catIcon[pw.category] || "📋";
      const metaParts = [];
      if (pw.duration_label) metaParts.push(pw.duration_label);
      if (pw.distance_km) metaParts.push(`${pw.distance_km} km`);
      if (pw.steps_count) metaParts.push(`${pw.steps_count} 步`);
      const selCls = pw.id === SELECTED_PLAN_ID ? "selected-plan" : "";
      cards.push(`
        <div class="cal-item planned cat-${pw.category} ${selCls}" data-plan-id="${pw.id}">
          <div class="cal-item-title">${icon} ${pw.title}</div>
          <div class="cal-item-meta">${metaParts.join(" · ") || "计划课表"}</div>
        </div>
      `);
    });

    (day.completed || []).forEach((act) => {
      const cIcon = catIcon[act.category] || "🏅";
      const distTxt = act.category === "swimming" && act.distance_km > 0
        ? `${Math.round(act.distance_km * 1000)}m · `
        : (act.distance_km > 0 ? `${act.distance_km} km · ` : "");
      cards.push(`
        <div class="cal-item completed">
          <div class="cal-item-title">✓ ${cIcon} ${act.name}</div>
          <div class="cal-item-meta">${distTxt}${act.duration_label} · TRIMP ${act.trimp}</div>
        </div>
      `);
    });

    if (!cards.length) {
      cards.push(`<div class="cal-rest-empty">${day.is_past ? "休息日" : "暂无安排"}</div>`);
    }

    return `
      <div class="cal-day-col ${day.is_today ? "is-today" : ""}">
        <div class="cal-day-head">
          <span><strong>${day.weekday}</strong> ${day.label}</span>
          ${day.is_today ? '<span class="cal-today-tag">今天</span>' : ""}
        </div>
        ${cards.join("")}
      </div>
    `;
  }).join("");

  grid.querySelectorAll(".cal-item.planned[data-plan-id]").forEach((el) => {
    el.addEventListener("click", () => {
      SELECTED_PLAN_ID = el.dataset.planId;
      renderWeeklyCalendar(cal);
    });
  });

  if (window.innerWidth <= 900) {
    const todayCol = grid.querySelector(".cal-day-col.is-today");
    if (todayCol) {
      grid.scrollLeft = Math.max(0, todayCol.offsetLeft - grid.offsetLeft - 8);
    }
  }
}

/* ==================== ACTIVITIES TABLE & FILTERING ==================== */
function renderActivitiesTable() {
  if (!STATE.data) return;
  const list = (STATE.data.activities || []).filter((a) => {
    const catOk = STATE.actCategory === "all" || a.category === STATE.actCategory;
    const srcOk = STATE.actSource === "all" || (a.source || "").toLowerCase().includes(STATE.actSource);
    return catOk && srcOk;
  });

  const totKm = list.reduce((s, a) => s + (a.distance_km || 0), 0);
  const totMin = list.reduce((s, a) => s + (a.duration_sec || 0) / 60, 0);
  const totElev = list.reduce((s, a) => s + (a.elevation_m || 0), 0);
  const totTrimp = list.reduce((s, a) => s + (a.trimp || 0), 0);

  $("actSummaryStrip").innerHTML = `
    <div class="act-sum-box"><span>筛选活动数</span><strong>${list.length} 条</strong></div>
    <div class="act-sum-box"><span>累计距离</span><strong>${totKm.toFixed(1)} km</strong></div>
    <div class="act-sum-box"><span>累计时长 / 爬升</span><strong>${(totMin / 60).toFixed(1)} h · ${Math.round(totElev)} m</strong></div>
    <div class="act-sum-box"><span>累计训练负荷 TRIMP</span><strong>${Math.round(totTrimp)}</strong></div>
  `;

  $("activitiesTableBody").innerHTML = list.map((a) => {
    const badges = (a.source || "").split("+").map((s) => {
      const clean = s === "demo" ? "garmin" : s;
      const label = s === "icloud" ? "iCloud" : (s === "demo" ? "示例" : s);
      return `<span class="src-chip ${clean}">${label}</span>`;
    }).join("");
    return `
      <tr>
        <td>${a.date}</td>
        <td><strong>${a.name}</strong></td>
        <td>${badges}</td>
        <td>${a.distance_km > 0 ? a.distance_km.toFixed(2) + " km" : "--"}</td>
        <td>${a.duration_label}</td>
        <td>${a.pace_label}</td>
        <td>${a.avg_hr ? `${a.avg_hr} / ${a.max_hr || "--"} bpm` : "--"}</td>
        <td>${a.elevation_m > 0 ? a.elevation_m + " m" : "--"}</td>
        <td><strong>${a.trimp}</strong></td>
        <td>${a.ef ? a.ef.toFixed(3) : "--"}</td>
      </tr>
    `;
  }).join("");
}

/* ==================== DATA SOURCE HUB RENDER ==================== */
function renderDataHubStatus(meta, integration) {
  const sources = meta.sources || {};
  const setBadge = (elId, info) => {
    const el = $(elId);
    if (!el || !info) return;
    if (info.status === "connected") {
      el.className = "pill pill-green-soft";
      el.textContent = `已连接 · ${info.last_sync ? info.last_sync.slice(11) : "实时"}`;
    } else if (info.status === "watching") {
      el.className = "pill pill-blue-soft";
      el.textContent = "监听中";
    } else if (info.status === "skipped") {
      el.className = "pill pill-gray";
      el.textContent = "无需接入";
    } else if (info.status === "needs_mfa" || info.status === "needs_permission") {
      el.className = "pill pill-amber-soft";
      el.textContent = info.status === "needs_mfa" ? "待填验证码" : "需系统权限";
    } else if (info.status === "error") {
      el.className = "pill pill-red-soft";
      el.textContent = "同步异常";
    } else {
      el.className = "pill pill-gray";
      el.textContent = "未接入";
    }
  };

  setBadge("statusBadgeGarmin", sources.garmin);
  setBadge("statusBadgeStrava", sources.strava);

  if (integration) {
    $("profAutoSyncMin").value = String(integration.auto_sync_minutes || 15);
  }

  // Populate saved config fields
  if (sources.garmin?.config?.email && !$("garminEmail").value) {
    $("garminEmail").value = sources.garmin.config.email;
  }
  if (typeof sources.garmin?.config?.is_cn === "boolean") {
    const radVal = sources.garmin.config.is_cn ? "cn" : "global";
    const radEl = document.querySelector(`input[name="garminRegion"][value="${radVal}"]`);
    if (radEl) radEl.checked = true;
  }
  const savedCid = sources.strava?.config?.client_id || "";
  if (/^\d+$/.test(savedCid) && !$("stravaClientId").value) {
    $("stravaClientId").value = savedCid;
  }

  const p = meta.profile || {};
  $("profName").value = p.name || "";
  $("profMaxHr").value = p.max_hr || 190;
  $("profRhr").value = p.resting_hr || 52;
  $("profLthr").value = p.lthr_bpm || 168;
  $("profVo2Garmin").value = p.vo2max_garmin || 54.4;
  $("profCyclingFtp").value = p.cycling_ftp || 225;
  $("profStrengthTarget").value = p.strength_target_28d || 8;
}

/* ==================== API CALLS & INTERACTIONS ==================== */
/* ==================== WEBCRYPTO AES-256-GCM CLOUD DECRYPTION & DUAL-MODE LOADER ==================== */
let IS_STATIC_CLOUD = false;
let CACHED_ENC_DOC = null;

function b64ToBytes(b64) {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

async function decryptCloudSnapshot(encDoc, passcode) {
  const enc = new TextEncoder();
  const keyMaterial = await crypto.subtle.importKey(
    "raw",
    enc.encode(passcode),
    { name: "PBKDF2" },
    false,
    ["deriveKey"]
  );
  const aesKey = await crypto.subtle.deriveKey(
    {
      name: "PBKDF2",
      salt: b64ToBytes(encDoc.salt),
      iterations: Number(encDoc.iter || 120000),
      hash: "SHA-256",
    },
    keyMaterial,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"]
  );
  const plainBuf = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: b64ToBytes(encDoc.iv) },
    aesKey,
    b64ToBytes(encDoc.ct)
  );
  return JSON.parse(new TextDecoder().decode(plainBuf));
}

function getApiBase() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("api")) {
    localStorage.setItem("pulse_remote_api", params.get("api").replace(/\/+$/, ""));
  }
  return localStorage.getItem("pulse_remote_api") || "";
}

function getLocalOverrides() {
  try {
    return JSON.parse(localStorage.getItem("pulse_local_overrides") || "{}");
  } catch (_) {
    return {};
  }
}

function saveLocalOverrides(patch) {
  const cur = getLocalOverrides();
  const next = { ...cur, ...patch };
  localStorage.setItem("pulse_local_overrides", JSON.stringify(next));
  return next;
}

function applyLocalOverrides(data) {
  if (!data || !IS_STATIC_CLOUD) return data;
  const ov = getLocalOverrides();
  if (ov.profile) {
    data.meta = data.meta || {};
    data.meta.profile = { ...(data.meta.profile || {}), ...ov.profile };
    if (ov.profile.name) data.meta.athlete_name = ov.profile.name;
    if (ov.profile.vo2max_garmin && data.athletic?.top_cards) {
      data.athletic.top_cards.vo2max_garmin = Number(ov.profile.vo2max_garmin);
      if (data.overview?.energy_bank) data.overview.energy_bank.vo2max = Number(ov.profile.vo2max_garmin);
    }
    if (ov.profile.cycling_ftp && data.athletic?.top_cards) {
      data.athletic.top_cards.cycling_ftp = Number(ov.profile.cycling_ftp);
      if (data.overview?.running_fitness) data.overview.running_fitness.cycling_ftp = Number(ov.profile.cycling_ftp);
    }
    if (ov.profile.lthr_bpm && data.athletic?.top_cards) {
      data.athletic.top_cards.lthr_bpm = Number(ov.profile.lthr_bpm);
    }
    if (ov.profile.strength_target_28d && data.athletic?.top_cards) {
      const tgt = Number(ov.profile.strength_target_28d);
      data.athletic.top_cards.strength_28d_target = tgt;
      data.athletic.top_cards.strength_28d_gap = Math.max(0, tgt - (data.athletic.top_cards.strength_28d_count || 0));
    }
  }
  if (ov.injury_log && data.overview?.injury_tracker) {
    data.overview.injury_tracker.latest_log = { ...(data.overview.injury_tracker.latest_log || {}), ...ov.injury_log };
  }
  if (ov.body_comp_extra && Array.isArray(ov.body_comp_extra) && data.overview?.body_composition) {
    const byDate = {};
    (data.overview.body_composition.history || []).forEach((x) => { byDate[x.date] = x; });
    ov.body_comp_extra.forEach((x) => { byDate[x.date] = { ...(byDate[x.date] || {}), ...x }; });
    const merged = Object.values(byDate).sort((a, b) => a.date.localeCompare(b.date));
    data.overview.body_composition.history = merged;
    data.overview.body_composition.latest = merged[merged.length - 1] || null;
  }
  return data;
}

async function loadDashboard() {
  const apiBase = getApiBase();
  // 1) Try Live Interactive Server (local Mac mini / Cloudflare HTTPS Tunnel)
  if (!window.location.hostname.endsWith("github.io") || apiBase) {
    try {
      const resp = await fetch(`${apiBase}/api/dashboard`, { cache: "no-store" });
      if (resp.ok) {
        const json = await resp.json();
        IS_STATIC_CLOUD = false;
        renderAll(json);
        return;
      }
    } catch (_) {
      if (!window.location.hostname.endsWith("github.io")) return;
    }
  }

  // 2) Open Direct Cloud Snapshot Mode (zero password, instant open on any device)
  IS_STATIC_CLOUD = true;
  let cloudJson = null;
  try {
    const plainResp = await fetch(`./data/dashboard.json?t=${Date.now()}`, { cache: "no-store" });
    if (plainResp.ok) {
      cloudJson = await plainResp.json();
    }
  } catch (_) {}

  if (cloudJson) {
    const data = applyLocalOverrides(cloudJson);
    $("unlockModal")?.classList.add("hidden");
    renderAll(data);
    const exp = data.cloud_snapshot?.exported_at || "";
    $("syncStatusText").textContent = `云端同步 ${exp ? exp.slice(11) : "实时"}`;
    return;
  }

  // Legacy encrypted fallback if dashboard.json is absent
  const encResp = await fetch(`./data/dashboard.enc.json?t=${Date.now()}`, { cache: "no-store" });
  if (!encResp.ok) {
    showToast("云端加密快照尚未生成");
    return;
  }
  CACHED_ENC_DOC = await encResp.json();
  const savedPw = localStorage.getItem("pulse_unlock_pass") || sessionStorage.getItem("pulse_unlock_pass");
  if (savedPw) {
    try {
      const data = await decryptCloudSnapshot(CACHED_ENC_DOC, savedPw);
      $("unlockModal")?.classList.add("hidden");
      renderAll(data);
      $("syncStatusText").textContent = `云端快照 ${(CACHED_ENC_DOC.exported_at || "").slice(11) || "已加密同步"}`;
      return;
    } catch (_) {
      localStorage.removeItem("pulse_unlock_pass");
      sessionStorage.removeItem("pulse_unlock_pass");
    }
  }
  $("unlockModal")?.classList.remove("hidden");
  $("unlockPassInput")?.focus();
}

function switchTab(tabName) {
  STATE.activeTab = tabName;
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${tabName}`);
  });
  // Re-render charts on visible tab so SVG measurements stay sharp
  if (STATE.data) renderAll(STATE.data);
}

async function triggerSyncAll() {
  if (IS_STATIC_CLOUD) {
    const btn = $("syncNowBtn");
    btn.classList.add("spinning");
    try {
      await loadDashboard();
      showToast("已重新拉取最新云端加密快照");
    } finally {
      btn.classList.remove("spinning");
    }
    return;
  }
  const btn = $("syncNowBtn");
  btn.classList.add("spinning");
  try {
    const resp = await fetch("/api/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: "all" }),
    });
    const res = await resp.json();
    await loadDashboard();
    const hasConnected = Object.keys(res.results || {}).length > 0;
    showToast(hasConnected ? "已完成 Garmin 与 Strava 数据同步" : "看板已刷新（可在「档案与追踪」管理 Garmin / Strava 连接）");
  } catch (err) {
    showToast("同步请求失败: " + err.message);
  } finally {
    btn.classList.remove("spinning");
  }
}

function setupEventListeners() {
  // Navigation tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.gotoTab));
  });

  $("dataModeBadge").addEventListener("click", () => switchTab("profile"));
  $("syncStatusPill").addEventListener("click", () => switchTab("profile"));
  $("syncNowBtn").addEventListener("click", triggerSyncAll);
  $("syncAllHubBtn").addEventListener("click", triggerSyncAll);

  // Theme toggle (Light / Dark)
  const savedTheme = localStorage.getItem("pulse_theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  $("themeToggleBtn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", cur);
    localStorage.setItem("pulse_theme", cur);
  });

  // Activity filters
  document.querySelectorAll("#actCategoryFilters .filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#actCategoryFilters .filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      STATE.actCategory = btn.dataset.cat;
      renderActivitiesTable();
    });
  });

  document.querySelectorAll("#actSourceFilters .filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#actSourceFilters .filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      STATE.actSource = btn.dataset.src;
      renderActivitiesTable();
    });
  });

  // 1. Garmin Connect Login + MFA
  $("btnConnectGarmin").addEventListener("click", async () => {
    const btn = $("btnConnectGarmin");
    if (btn.disabled) return;
    const isCn = document.querySelector('input[name="garminRegion"]:checked').value === "cn";
    const email = $("garminEmail").value.trim();
    const password = $("garminPassword").value;
    const mfaCode = $("garminMfaCode").value.trim();
    const days = Number($("garminSyncDays").value || 30);
    const fb = $("garminFeedback");

    btn.disabled = true;
    const origText = btn.textContent;
    btn.textContent = "正在登录并同步 Garmin 数据...";
    fb.style.color = "var(--text-secondary)";
    fb.textContent = "正在连接 Garmin Connect 验证账号（如选错区域会自动匹配国服/国际服）...";

    try {
      const resp = await fetch("/api/connect/garmin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, is_cn: isCn, mfa_code: mfaCode || null, days }),
      });
      const res = await resp.json();
      if (typeof res.is_cn === "boolean") {
        const rad = document.querySelector(`input[name="garminRegion"][value="${res.is_cn ? "cn" : "global"}"]`);
        if (rad) rad.checked = true;
      }
      if (res.needs_mfa) {
        $("garminMfaBox").classList.remove("hidden");
        $("garminMfaCode").focus();
        fb.style.color = "#d97706";
        fb.textContent = res.message || res.error;
        return;
      }
      if (res.ok) {
        $("garminMfaBox").classList.add("hidden");
        $("garminMfaCode").value = "";
        fb.style.color = "#10b981";
        fb.textContent = `✅ 已同步 ${res.days_synced} 天 Garmin 体征与 ${res.activities_synced} 条活动！${res.region_note || ""}`;
        showToast("🎉 Garmin 设备数据同步完成！");
        await loadDashboard();
      } else {
        fb.style.color = "#dc2626";
        fb.textContent = `❌ ${res.error}`;
      }
    } catch (err) {
      fb.style.color = "#dc2626";
      fb.textContent = `❌ 网络请求异常: ${err.message}`;
    } finally {
      btn.disabled = false;
      btn.textContent = origText;
    }
  });

  // 3. Strava OAuth, Token & Archive Import
  $("btnConnectStravaOauth").addEventListener("click", async () => {
    const client_id = $("stravaClientId").value.trim();
    const client_secret = $("stravaClientSecret").value.trim();
    const fb = $("stravaFeedback");

    if (!client_id || /@/.test(client_id) || !/^\d+$/.test(client_id)) {
      fb.style.color = "#d97706";
      fb.textContent = "⚠️ Client ID 必须是纯数字编号（不是登录邮箱）。请按上方 3 步说明打开 strava.com/settings/api 获取纯数字 Client ID 和 40 位 Client Secret。";
      return;
    }

    fb.style.color = "var(--text-secondary)";
    fb.textContent = "正在生成 Strava 官方 OAuth 授权跳转链接...";
    const resp = await fetch("/api/connect/strava", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "oauth", client_id, client_secret }),
    });
    const res = await resp.json();
    if (res.ok && res.authorize_url) {
      window.location.href = res.authorize_url;
    } else {
      fb.style.color = "#dc2626";
      fb.textContent = `❌ ${res.error || "无法生成授权链接"}`;
    }
  });

  $("btnConnectStravaToken").addEventListener("click", async () => {
    const access_token = $("stravaDirectToken").value.trim();
    const fb = $("stravaFeedback");
    fb.style.color = "var(--text-secondary)";
    fb.textContent = "正在通过 Access Token 拉取 Strava 运动记录...";
    const resp = await fetch("/api/connect/strava", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: "token", access_token }),
    });
    const res = await resp.json();
    if (res.ok) {
      fb.style.color = "#10b981";
      fb.textContent = `✅ 已同步 ${res.activities_synced} 条 Strava 活动！`;
      showToast("Strava 运动数据同步成功！");
      await loadDashboard();
    } else {
      fb.style.color = "#dc2626";
      fb.textContent = `❌ ${res.error}`;
    }
  });

  const stravaFile = $("stravaFileInput");
  if (stravaFile) {
    stravaFile.addEventListener("change", async () => {
      if (!stravaFile.files.length) return;
      const f = stravaFile.files[0];
      $("stravaUploadText").textContent = `正在导入 ${f.name}...`;
      try {
        const resp = await fetch("/api/upload/strava", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Filename": encodeURIComponent(f.name),
          },
          body: f,
        });
        const res = await resp.json();
        if (res.ok) {
          $("stravaUploadText").textContent = `✅ 成功导入 ${res.activities_synced} 条 Strava 活动`;
          showToast(`已导入 ${res.activities_synced} 条 Strava 历史活动！`);
          await loadDashboard();
        } else {
          $("stravaUploadText").textContent = `❌ ${res.error}`;
        }
      } catch (err) {
        $("stravaUploadText").textContent = `❌ 上传失败: ${err.message}`;
      }
    });
  }

  // 4. Athlete Profile Save (works on both Local Server and GitHub Pages Cloud Mode!)
  $("btnSaveProfile").addEventListener("click", async () => {
    const body = {
      name: $("profName").value.trim(),
      max_hr: Number($("profMaxHr").value),
      resting_hr: Number($("profRhr").value),
      lthr_bpm: Number($("profLthr").value),
      vo2max_garmin: Number($("profVo2Garmin").value),
      cycling_ftp: Number($("profCyclingFtp").value),
      strength_target_28d: Number($("profStrengthTarget").value),
      auto_sync_minutes: Number($("profAutoSyncMin").value),
    };
    if (IS_STATIC_CLOUD && !getApiBase()) {
      saveLocalOverrides({ profile: body });
      if (STATE.data) {
        renderAll(applyLocalOverrides(STATE.data));
      }
      showToast(`✅ 档案已保存（${body.name || "已更新"}），本设备已即时生效`);
      return;
    }
    try {
      const resp = await fetch(`${getApiBase()}/api/profile`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const res = await resp.json();
      if (res.ok) {
        showToast("✅ 生理档案与自动刷新设置已保存");
        await loadDashboard();
      } else {
        showToast(`保存失败：${res.error || "请稍后重试"}`);
      }
    } catch (err) {
      saveLocalOverrides({ profile: body });
      if (STATE.data) renderAll(applyLocalOverrides(STATE.data));
      showToast("✅ 已保存在本地浏览器并生效");
    }
  });

  // Body Composition Metric Tabs & Quick Entry
  document.querySelectorAll("#bcMetricTabs .filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#bcMetricTabs .filter-pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      ACTIVE_BC_METRIC = btn.dataset.bcMetric;
      if (STATE.data?.overview?.body_composition) renderBodyComposition(STATE.data.overview.body_composition);
    });
  });

  if ($("btnToggleBcAdd")) {
    $("btnToggleBcAdd").addEventListener("click", () => {
      const dr = $("bcAddDrawer");
      dr.classList.toggle("hidden");
      if (!dr.classList.contains("hidden") && !$("bcDate").value) {
        $("bcDate").value = STATE.data?.overview?.training_calendar?.today || new Date().toISOString().slice(0, 10);
      }
    });
  }

  if ($("btnSaveBcEntry")) {
    $("btnSaveBcEntry").addEventListener("click", async () => {
      const entry = {
        date: $("bcDate").value || new Date().toISOString().slice(0, 10),
        label: ($("bcDate").value || new Date().toISOString().slice(0, 10)).slice(5),
        measured_at: `${$("bcDate").value || new Date().toISOString().slice(0, 10)} 09:00`,
        weight_kg: Number($("bcWeight").value || 0),
        body_fat_pct: $("bcFat").value ? Number($("bcFat").value) : null,
        skeletal_muscle_kg: $("bcMuscle").value ? Number($("bcMuscle").value) : null,
        visceral_fat: $("bcVisceral").value ? Number($("bcVisceral").value) : null,
        body_score: $("bcScore").value ? Number($("bcScore").value) : null,
        note: $("bcNote").value.trim(),
      };
      if (!entry.weight_kg) {
        showToast("请先输入体重 (kg)");
        return;
      }
      if (IS_STATIC_CLOUD && !getApiBase()) {
        const cur = getLocalOverrides().body_comp_extra || [];
        const nextList = cur.filter((x) => x.date !== entry.date).concat([entry]);
        saveLocalOverrides({ body_comp_extra: nextList });
        $("bcAddDrawer").classList.add("hidden");
        if (STATE.data) renderAll(applyLocalOverrides(STATE.data));
        showToast("✅ 已记录本次称重并更新趋势图");
        return;
      }
      const resp = await fetch(`${getApiBase()}/api/body-composition`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(entry),
      });
      const res = await resp.json();
      if (res.ok) {
        $("bcAddDrawer").classList.add("hidden");
        showToast("✅ 体脂秤数据已保存并更新趋势图");
        await loadDashboard();
      } else {
        showToast(res.error || "保存失败");
      }
    });
  }

  // Technical Focus extra toggle & new note creator
  if ($("btnToggleTechExtra")) {
    $("btnToggleTechExtra").addEventListener("click", () => {
      SHOW_TECH_EXTRA = !SHOW_TECH_EXTRA;
      if (STATE.data?.overview?.tech_focus) renderTechFocus(STATE.data.overview.tech_focus);
    });
  }
  if ($("btnToggleTechAdd")) {
    $("btnToggleTechAdd").addEventListener("click", () => {
      $("techAddDrawer").classList.toggle("hidden");
    });
  }
  if ($("btnSaveTechFocus")) {
    $("btnSaveTechFocus").addEventListener("click", async () => {
      const resp = await fetch("/api/tech-focus", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sport_key: $("tfSportKey").value,
          title: $("tfTitle").value.trim(),
          mantra_html: $("tfMantra").value.trim(),
          points_text: $("tfPoints").value.trim(),
        }),
      });
      const res = await resp.json();
      if (res.ok) {
        $("techAddDrawer").classList.add("hidden");
        $("tfTitle").value = "";
        $("tfMantra").value = "";
        $("tfPoints").value = "";
        ACTIVE_TECH_ID = res.id;
        showToast("已保存专项技术重点");
        await loadDashboard();
      } else {
        showToast(res.error || "保存失败");
      }
    });
  }

  // Injury check-in & MRI editor
  if ($("btnToggleInjuryLog")) {
    $("btnToggleInjuryLog").addEventListener("click", () => {
      $("injuryEditorDrawer").classList.toggle("hidden");
    });
  }
  if ($("btnSaveInjuryLog")) {
    $("btnSaveInjuryLog").addEventListener("click", async () => {
      const logPayload = {
        mode: "log",
        left_pain: Number($("injLeftPain").value || 0),
        right_pain: Number($("injRightPain").value || 0),
        swelling: $("injSwelling").value,
        stiffness: $("injStiffness").value,
        rehab_done: $("injRehabDone").checked,
        note: $("injNote").value.trim(),
      };
      if (IS_STATIC_CLOUD && !getApiBase()) {
        saveLocalOverrides({ injury_log: logPayload });
        $("injuryEditorDrawer").classList.add("hidden");
        if (STATE.data) renderAll(applyLocalOverrides(STATE.data));
        showToast("✅ 今日双膝体感打卡已保存在本设备");
        return;
      }
      const resp = await fetch(`${getApiBase()}/api/injury`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(logPayload),
      });
      const res = await resp.json();
      if (res.ok) {
        $("injuryEditorDrawer").classList.add("hidden");
        showToast("已记录今日双膝体感状态");
        await loadDashboard();
      }
    });
  }
  if ($("btnSaveMriProfile")) {
    $("btnSaveMriProfile").addEventListener("click", async () => {
      const curL = STATE.data?.overview?.injury_tracker?.left_knee || {};
      const curR = STATE.data?.overview?.injury_tracker?.right_knee || {};
      const resp = await fetch("/api/injury", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: "profile",
          left_knee: { ...curL, status_tag: $("mriLeftTag").value.trim(), diagnosis_text: $("mriLeftDiag").value.trim() },
          right_knee: { ...curR, status_tag: $("mriRightTag").value.trim(), diagnosis_text: $("mriRightDiag").value.trim() },
        }),
      });
      const res = await resp.json();
      if (res.ok) {
        $("injuryEditorDrawer").classList.add("hidden");
        showToast("已更新双膝核磁共振档案");
        await loadDashboard();
      }
    });
  }

  // Quick add manual planned workout (e.g. non-structured TrainingPeaks text workouts)
  if ($("btnAddPlanToggle")) {
    $("btnAddPlanToggle").addEventListener("click", () => {
      const form = $("addPlanInlineForm");
      form.classList.toggle("hidden");
      if (!form.classList.contains("hidden") && !$("newPlanDate").value) {
        $("newPlanDate").value = STATE.data?.overview?.training_calendar?.today || "";
      }
    });
  }
  if ($("btnSaveNewPlan")) {
    $("btnSaveNewPlan").addEventListener("click", async () => {
      const payload = {
        date: $("newPlanDate").value,
        category: $("newPlanCat").value,
        title: $("newPlanTitle").value.trim(),
        duration_min: $("newPlanMin").value,
        description: $("newPlanDesc").value.trim(),
      };
      const resp = await fetch("/api/planned-workout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const res = await resp.json();
      if (res.ok) {
        $("addPlanInlineForm").classList.add("hidden");
        $("newPlanTitle").value = "";
        $("newPlanMin").value = "";
        $("newPlanDesc").value = "";
        SELECTED_PLAN_ID = res.id;
        showToast("已添加训练课表");
        await loadDashboard();
      } else {
        showToast(res.error || "保存失败");
      }
    });
  }

  // Cloud AES-256 Unlock Modal Handler
  const doUnlock = async () => {
    if (!CACHED_ENC_DOC) return;
    const pw = ($("unlockPassInput")?.value || "").trim();
    const errEl = $("unlockErrorMsg");
    if (!pw) {
      if (errEl) errEl.textContent = "请输入访问口令";
      return;
    }
    try {
      const data = await decryptCloudSnapshot(CACHED_ENC_DOC, pw);
      if ($("unlockRememberChk")?.checked) {
        localStorage.setItem("pulse_unlock_pass", pw);
      } else {
        sessionStorage.setItem("pulse_unlock_pass", pw);
      }
      if (errEl) errEl.textContent = "";
      $("unlockModal")?.classList.add("hidden");
      renderAll(data);
      $("syncStatusText").textContent = `云端快照 ${(CACHED_ENC_DOC.exported_at || "").slice(11) || "已同步"}`;
      showToast("🔓 已在本地解密加载看板");
    } catch (_) {
      if (errEl) errEl.textContent = "口令不正确，无法解密数据";
    }
  };
  if ($("btnUnlockConfirm")) {
    $("btnUnlockConfirm").addEventListener("click", doUnlock);
  }
  if ($("unlockPassInput")) {
    $("unlockPassInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") doUnlock();
    });
  }

  // Server-Sent Events (SSE) for zero-refresh live Chrome updates
  if (!window.location.hostname.endsWith("github.io")) {
    try {
      const evtSource = new EventSource(`${getApiBase()}/api/events`);
      evtSource.addEventListener("sync_update", () => {
        loadDashboard();
      });
      evtSource.addEventListener("garmin_progress", (e) => {
        try {
          const d = JSON.parse(e.data);
          const fb = $("garminFeedback");
          if (fb && d.message) {
            fb.style.color = "#0284c7";
            fb.textContent = `⏳ ${d.message}`;
          }
        } catch (_) {}
      });
    } catch (_) {}
  }
}

// Check URL query flags (e.g. returning from Strava OAuth callback)
function checkUrlParams() {
  const params = new URLSearchParams(window.location.search);
  if (params.get("strava") === "connected") {
    showToast("🎉 Strava OAuth 授权并同步成功！");
    window.history.replaceState({}, "", "/");
  } else if (params.get("strava") === "error") {
    switchTab("profile");
    showToast("Strava 授权未完成，请检查 Client ID / Secret 配置");
    window.history.replaceState({}, "", "/");
  }
}

/* ==================== PROJECT 150: LONGEVITY & IMMORTALITY MODULE ==================== */
const LONGEVITY_STORAGE_KEY = "pulse_project_150_state_v1";
let ACTIVE_LG_BIO_FILTER = "all";
let ACTIVE_LG_ISSUE_IDX = 0;
let LG_LISTENERS_BOUND = false;

const LONGEVITY_WEEKLY_ISSUES = [
  {
    id: "W01",
    label: "W01 · 01-02 创刊号",
    badge: "第 1 期 · 2027-01-02 创刊",
    focus: "清零 P0 医疗隐患 + 补足力量/躯干肌短板 + 双膝与颈椎护栏",
    work: [
      "<strong>对抗项韧带钙化（伏案 + TT 车姿）</strong>：显示器顶边齐眼平视，彻底告别低头看笔记本；每 45 分钟做 60 秒「收下巴（Chin Tuck）+ 胸椎伸展」，夜间换低枕保持颈椎中立。",
      "<strong>久坐防内痔与前列腺减压</strong>：t-PSA 0.24 非常优秀；深度阅读、看项目报告与开会优先站坐交替（45:15），如厕严控 &lt;3 分钟。",
      "<strong>护眼与跨地节律锚定</strong>：左眼裸眼 0.2 提示用眼负荷重；起床 30 分钟内户外自然光 15 分钟，兼顾视疲劳缓解与北京/香港/巴厘岛差旅昼夜节律稳定。",
    ],
    fitness: [
      "<strong>补足 28 天力量短板（当前缺口重点）</strong>：躯干骨骼肌 6.8 kg 偏低、28 天力量未达 8 次目标；每周固定安排 2 次 35–45 min 护膝力量（半蹲 ≤70° 不锁死膝 + 臀桥/罗马尼亚硬拉 + 死虫/侧桥抗旋），这是 60–150 岁防跌倒与保骨密度的核心资产。",
      "<strong>铁三 / HYROX 双膝百年保护</strong>：结合协和双膝 MRI（右膝内侧半月板变薄+少许骨髓水肿），严格执行跑一休一、高步频 178+、禁下坡、骑行高踏频 90rpm+、禁蛙泳腿；维持 55%+ 无冲击有氧占比（自由泳 + 骑行）。",
      "<strong>免疫恢复与冷热疗时机</strong>：WBC 3.37 / 中性粒 1.73 临界偏低，睡眠 &lt;6h 或 HRV 下探时严禁硬顶大课；桑拿 15–20 min 安排在耐力/恢复日，冰浴避开增肌力量课后 4 小时内以保护 mTOR 合成信号。",
    ],
    maintenance: [
      "<strong>压低 ApoB / LDL（2.92）与内脏脂肪（9.0 临界）</strong>：每日摄入 10–15g 可溶性膳食纤维（燕麦 β-葡聚糖、洋车前子壳、豆类），以特级初榨橄榄油、深海鱼替代红肉与黄油饱和脂肪，同步保证 1.6g/kg 优质蛋白护肌肉。",
      "<strong>消除「炎性衰老（Inflammaging）」源头</strong>：1 个月内充填 4 颗龋齿（4A/1A/1B/6C）并坚持每日牙线/冲牙器；泳池游后与早晚坚持等渗生理盐水洗鼻，缓解变应性鼻炎与慢性咽炎、保障夜间全程鼻呼吸。",
      "<strong>微调糖代谢向顶级区间迈进</strong>：晚餐后散步 10–15 分钟压平餐后血糖波峰、睡前 3 小时停食，推动 HbA1c（5.4% → &lt;5.2%）与空腹胰岛素（6.74 → &lt;5.0）继续下探。",
    ],
    science: [
      {
        tier: "Tier A · 强临床证据（立即执行）",
        cls: "pill-green-soft",
        text: "VO₂max 维持同龄前 5%（当前 54.4）与终身极低 ApoB/LDL，是目前大规模人类队列中降低全因死亡率最强的双引擎。",
      },
      {
        tier: "Tier B · 早期人体 / 观察（医生评估）",
        cls: "pill-amber-soft",
        text: "规律桑拿热暴露（热休克蛋白与心血管保护）、高纯度 Omega-3 与表观遗传时钟（DunedinPACE）适合纳入年度精细化追踪。",
      },
      {
        tier: "Tier C · 永生前沿雷达（2030s–2050s）",
        cls: "pill-indigo-soft",
        text: "表观遗传部分重编程（OSK）、靶向衰老细胞清除（Senolytics）与 AI 精准器官再生是跨入 150 岁 LEV 的核心技术期权。",
      },
    ],
  },
];

const LONGEVITY_MED_TASKS = [
  {
    id: "lg_m_thyroid",
    priority: "P0 · 1-2周内",
    level: "red",
    title: "三甲甲状腺专科复评左叶 C-TIRADS 4a 结节（10.3×7.3 mm 伴钙化）",
    desc: "边界清、无血流、TSH 1.59 正常；超 1cm 4a 结节需高分辨率彩超复评（+甲功五项/抗体/降钙素），明确是否穿刺（FNA）或 3–6 月随访。",
  },
  {
    id: "lg_m_bp",
    priority: "P1 · 本周居家",
    level: "amber",
    title: "连续 3 天静息复测左右双臂血压（核查第 30 页 Δ22 mmHg 压差）",
    desc: "体检动脉硬化单示左上臂 136/77、右上臂 114/72；静坐 5 分钟同臂式血压计双臂复测，若持续差值 &gt;15 mmHg 需排查锁骨下动脉。",
  },
  {
    id: "lg_m_cbc",
    priority: "P1 · 2-4周休整后",
    level: "amber",
    title: "减载休整后复查血常规（WBC 3.37 / NEUT# 1.73）+ 顺手加测 ApoB / Lp(a)",
    desc: "选连续 2–3 天轻松/休息且睡眠充足后抽血，确认是否为耐力运动员假性白细胞偏低，并补齐 150 岁核心心血管指标。",
  },
  {
    id: "lg_m_dental",
    priority: "P2 · 1个月内",
    level: "blue",
    title: "口腔科充填 4 颗龋齿（4A / 1A / 1B / 6C）+ 牙周洁治",
    desc: "清除持续性口腔低度细菌炎症通道，降低长期心血管与神经退行性炎性衰老风险。",
  },
  {
    id: "lg_m_liver",
    priority: "P3 · 3-6个月",
    level: "green",
    title: "复查肝胆超声（肝血管瘤 9.7×8.5 mm）+ 规划 42 岁无痛胃肠镜基线",
    desc: "对照血管瘤大小与间接胆红素（17.0↑）；已满 42 岁且伴内痔，建议今年完成一次无痛胃肠镜建立消化道长寿零风险基线。",
  },
];

const LONGEVITY_DEEP_TESTS = [
  { name: "ApoB（载脂蛋白 B）", target: "目标 &lt; 60–70 mg/dL", desc: "精准度量致动脉粥样硬化颗粒总数，心血管 150 岁第一指标。" },
  { name: "Lp(a)（脂蛋白 a）", target: "一生测 1 次 · &lt; 30 mg/dL", desc: "基因决定的独立心血管风险因子，常规体检完全未覆盖。" },
  { name: "hs-CRP（超敏 C 反应蛋白）", target: "目标 &lt; 0.5–1.0 mg/L", desc: "量化全身炎性衰老水平，监控鼻咽炎与高负荷训练恢复。" },
  { name: "胱抑素 C（Cystatin C）", target: "参考区间中下段", desc: "铁三/力量人群肌酐（86）易偏高，用它评估真实肾小球滤过率。" },
  { name: "25-OH-VitD &amp; 同型半胱氨酸", target: "VitD 40–60 · Hcy &lt; 8", desc: "兼顾免疫、骨密度（双膝保护）与脑血管抗衰。" },
  { name: "DEXA 骨密度 + 胃肠镜基准", target: "高骨密度 · 零息肉", desc: "精准量化内脏脂肪与骨矿含量，40+ 消化道早筛金标准。" },
];

const LONGEVITY_HABITS = [
  { id: "lg_h_neck", name: "💻 齐眼工位 + 每45分站立微休（护颈防内痔）" },
  { id: "lg_h_sun", name: "☀️ 晨间户外自然光 15min（节律 + 护左眼）" },
  { id: "lg_h_fiber", name: "🥗 10g+ 可溶性纤维 + 控饱和脂肪（降ApoB/内脂）" },
  { id: "lg_h_walk", name: "🚶 晚餐后散步 10–15min（压平餐后血糖峰）" },
  { id: "lg_h_ent", name: "🌊 盐水洗鼻 + 牙线冲牙（清除鼻咽/口腔慢性炎）" },
  { id: "lg_h_sleep", name: "🌙 睡前 3h 停食 + 低枕鼻呼吸（保障深睡与WBC修复）" },
];

function loadLongevityState() {
  try {
    const raw = localStorage.getItem(LONGEVITY_STORAGE_KEY);
    if (raw) return JSON.parse(raw);
  } catch (_) {}
  return { medical: {}, habits: {} };
}

function saveLongevityState(st) {
  try {
    localStorage.setItem(LONGEVITY_STORAGE_KEY, JSON.stringify(st));
  } catch (_) {}
}

function buildLongevityBiomarkers(data) {
  const bc = data?.overview?.body_composition?.latest || {};
  const ath = data?.athletic?.top_cards || {};
  const inj = data?.overview?.injury_tracker || {};
  const strCnt = ath.strength_28d_count ?? 4;
  const strTarget = ath.strength_28d_target ?? 8;
  const vo2 = ath.primary_vo2max ? Number(ath.primary_vo2max).toFixed(1) : "54.4";
  const vf = bc.visceral_fat ?? 9.0;
  const sm = bc.skeletal_muscle_kg ?? 30.8;
  const trunkM = bc.seg?.trunk_muscle ?? 6.8;
  const lowImp = inj.biomechanics?.low_impact_pct ?? 57;

  return [
    {
      name: "甲状腺左叶结节（C-TIRADS 4a）",
      val: "10.3×7.3 mm 伴钙化（TSH 1.59 正常）",
      target: "三甲专科高分辨超声复评 / 明确性质",
      cat: "p0",
      badge: "P0 首位闭环",
      note: "150 岁计划绝不留未知肿瘤风险，边界清无血流但超 1cm，建议 1–2 周内完成专科评估。",
    },
    {
      name: "双上臂收缩压不对称（第 30 页隐藏警示）",
      val: "左 136/77 vs 右 114/72（Δ22 mmHg）",
      target: "双臂均 &lt;120/80 且压差 &lt;10 mmHg",
      cat: "p0",
      badge: "P1 静息复测",
      note: "虽 baPWV（1286/1255）与 ABI 正常，仍需居家静息连测 3 天排除体位误差或锁骨下动脉异常。",
    },
    {
      name: "白细胞 / 中性粒 / 大血小板",
      val: "WBC 3.37↓ / NEUT# 1.73↓ / P-LCC 28↓",
      target: "稳定在正常下限以上 · 无过训免疫抑制",
      cat: "p0",
      badge: "P1 休整复查",
      note: "血小板总数 202 正常；熬夜或连续高负荷后避免硬顶大课，2–4 周休整后复查确认基线。",
    },
    {
      name: "口腔 4 颗龋齿 + 肝血管瘤随访",
      val: "龋齿 4A/1A/1B/6C · 肝高回声 9.7×8.5mm",
      target: "零龋洞零牙周炎 · 6月超声稳定无增长",
      cat: "p0",
      badge: "P2-P3 闭环",
      note: "清除口腔慢性炎症通道，同时 6 个月后复查肝脏超声与间接胆红素（17.0↑）。",
    },
    {
      name: "总胆固醇 TC / LDL-C（动脉粥样硬化防线）",
      val: "TC 5.31↑ / LDL-C 2.92 mmol/L",
      target: "LDL &lt; 1.8–2.0 · ApoB &lt; 70 mg/dL",
      cat: "opt",
      badge: "150岁极致降脂",
      note: "虽然颈动脉零斑块且 AI 1.67 极佳，但 150 岁目标需将致斑块颗粒压到更低并加测 ApoB/Lp(a)。",
    },
    {
      name: "28 天力量 + 身体成分（内脏脂肪 / 躯干肌）",
      val: `力量 ${strCnt}/${strTarget} 次 · 骨骼肌 ${sm}kg（躯干 ${trunkM}kg）· 内脂 ${vf}`,
      target: "28天力量 ≥8 次 · 内脏脂肪 ≤7 · 提升核心肌量",
      cat: "opt",
      badge: "实时联动短板",
      note: "已直接联动您的 Garmin 力量记录与体脂秤数据：补齐护膝力量与核心肌群是抗衰关键杠杆。",
    },
    {
      name: "双膝 MRI + 颈椎项韧带钙化（结构百年保鲜）",
      val: `右膝变薄/水肿 · 项韧带钙化 · 无冲击有氧 ${lowImp}%`,
      target: "双膝零肿胀无痛 · 颈深屈肌强健",
      cat: "opt",
      badge: "关节护栏",
      note: "跑一休一 178+ 步频、骑行 90rpm+、禁蛙泳腿；工位齐眼与骑行定时抬头放松颈椎。",
    },
    {
      name: "糖代谢 + 鼻咽慢性炎（HbA1c / 胰岛素 / 鼻炎）",
      val: "HbA1c 5.4% · INS 6.74 · 过敏性鼻炎/慢性咽炎",
      target: "HbA1c &lt;5.2% · INS &lt;5.0 · 夜间全程鼻呼吸",
      cat: "opt",
      badge: "代谢与抗炎",
      note: "HOMA-IR 1.44 良好，通过餐后散步与泳后盐水洗鼻进一步提升胰岛素敏感与深睡质量。",
    },
    {
      name: "心肺 VO₂max &amp; 静息心脏储备（顶级资产）",
      val: `Garmin VO₂max ${vo2}（前 5%）· ECG 49 bpm`,
      target: "终身保持同龄前 5% 心肺储备",
      cat: "elite",
      badge: "S 级长寿资产",
      note: "心脏彩超全正常、颈动脉光滑无斑块，是迈向 150 岁最强大的全因死亡率保护伞。",
    },
    {
      name: "高保护性 HDL-C / 低甘油三酯 / 低 PSA",
      val: "HDL 1.99 · TG 0.67（比值 0.34）· PSA 0.24",
      target: "维持 TG/HDL &lt; 0.8 · 12项肿标全阴",
      cat: "elite",
      badge: "卓越基线",
      note: "腰围 77 cm、HP 阴性、肝酶 ALT 20/AST 21 极佳，说明底层代谢与内环境底子非常优秀。",
    },
  ];
}

function renderLongevityRadarSvg(axes) {
  const wrap = $("lgRadarWrap");
  if (!wrap) return;
  const size = 270;
  const cx = size / 2;
  const cy = size / 2;
  const rMax = 88;
  const n = axes.length;
  const pt = (i, pct) => {
    const a = (Math.PI * 2 * i) / n - Math.PI / 2;
    const r = (rMax * pct) / 100;
    return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
  };

  let grid = "";
  [25, 50, 75, 100].forEach((lv) => {
    const pts = axes.map((_, i) => pt(i, lv).join(",")).join(" ");
    grid += `<polygon points="${pts}" fill="none" stroke="var(--border-card)" stroke-width="1" ${lv < 100 ? 'stroke-dasharray="2,2"' : ""} />`;
  });

  let spokes = "";
  let labels = "";
  axes.forEach((ax, i) => {
    const [x, y] = pt(i, 100);
    spokes += `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="var(--border-card)" stroke-width="1" />`;
    const [lx, ly] = pt(i, 124);
    const anchor = Math.abs(lx - cx) < 10 ? "middle" : lx > cx ? "start" : "end";
    labels += `<text x="${lx}" y="${ly}" text-anchor="${anchor}" dominant-baseline="middle" font-size="11.5" font-weight="600" fill="var(--text-main)">${ax.label}</text>`;
    labels += `<text x="${lx}" y="${ly + 14}" text-anchor="${anchor}" dominant-baseline="middle" font-size="11" fill="var(--text-muted)">${ax.score}</text>`;
  });

  const dataPts = axes.map((ax, i) => pt(i, ax.score).join(",")).join(" ");
  const dots = axes.map((ax, i) => {
    const [x, y] = pt(i, ax.score);
    return `<circle cx="${x}" cy="${y}" r="4" fill="#4f46e5" stroke="var(--bg-card)" stroke-width="1.5" />`;
  }).join("");

  wrap.innerHTML = `
    <svg viewBox="0 0 ${size} ${size}" style="width:100%;max-width:295px;height:auto;overflow:visible" role="img" aria-label="六维长寿基线雷达图">
      ${grid}
      ${spokes}
      <polygon points="${dataPts}" fill="rgba(79,70,229,0.16)" stroke="#4f46e5" stroke-width="2.2" />
      ${dots}
      ${labels}
    </svg>
  `;

  const chips = $("lgRadarScores");
  if (chips) {
    chips.innerHTML = axes.map((ax) => `
      <div class="lg-radar-chip">
        <span>${ax.label}</span>
        <strong>${ax.score}</strong>
      </div>
    `).join("");
  }
}

function updateLongevitySimulator() {
  const elLipid = $("lgSimLipid");
  if (!elLipid) return;
  const lipid = Number(elLipid.value);
  const fit = Number($("lgSimFit").value);
  const screen = Number($("lgSimScreen").value);
  const rec = Number($("lgSimRec").value);
  const tech = Number($("lgSimTech").value);

  $("lgSimLipidVal").textContent = `${lipid}%`;
  $("lgSimFitVal").textContent = `${fit}%`;
  $("lgSimScreenVal").textContent = `${screen}%`;
  $("lgSimRecVal").textContent = `${rec}%`;
  $("lgSimTechVal").textContent = tech < 35 ? "保守" : tech < 75 ? "中（现实乐观）" : "积极（2040s 强 LEV）";

  const baseScore = lipid * 0.28 + fit * 0.30 + screen * 0.24 + rec * 0.18;
  const healthspan = Math.round(68 + (baseScore / 100) * 26);
  const techBoost = baseScore >= 65 ? (tech / 100) * ((baseScore - 40) / 60) * 62 : (tech / 100) * 18;
  const levAge = Math.min(155, Math.round(healthspan + 6 + techBoost));
  const readiness = Math.min(100, Math.round(baseScore * 0.85 + tech * 0.15));

  $("lgSimOutHealthspan").textContent = `${healthspan} 岁`;
  $("lgSimOutLev").textContent = `${levAge} 岁`;
  $("lgSimOutScore").textContent = `${readiness} / 100`;

  const w = 520, h = 180, padL = 44, padR = 16, padT = 22, padB = 28;
  const xOf = (age) => padL + ((age - 42) / (150 - 42)) * (w - padL - padR);
  const yOf = (v) => padT + ((100 - v) / 100) * (h - padT - padB);
  const ages = [42, 55, 65, 75, 85, 95, 110, 130, 150];

  const avgPts = ages.map((a) => {
    const v = Math.max(0, 92 - Math.pow(Math.max(0, a - 42), 1.38) * 0.42);
    return `${xOf(a).toFixed(1)},${yOf(v).toFixed(1)}`;
  }).join(" ");

  const projPts = ages.map((a) => {
    let v = 95;
    if (a <= 75) {
      v = 95 - (a - 42) * (0.45 - (baseScore / 100) * 0.25);
    } else {
      const dec = (a - 75) * (0.95 - (baseScore / 100) * 0.40);
      const boost = (tech / 100) * Math.min(48, (a - 70) * 0.62) * (baseScore / 100);
      v = (95 - 33 * (0.45 - (baseScore / 100) * 0.25)) - dec + boost;
    }
    if (a > levAge) v = Math.max(0, v - (a - levAge) * 2.5);
    v = Math.max(0, Math.min(96, v));
    return `${xOf(a).toFixed(1)},${yOf(v).toFixed(1)}`;
  }).join(" ");

  const ticks = [42, 60, 80, 100, 125, 150].map((a) => `
    <line x1="${xOf(a)}" y1="${padT}" x2="${xOf(a)}" y2="${h - padB}" stroke="var(--border-card)" stroke-width="1" stroke-dasharray="2,3" />
    <text x="${xOf(a)}" y="${h - 8}" text-anchor="middle" font-size="11" fill="var(--text-muted)">${a}岁</text>
  `).join("");

  $("lgSimChart").innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" style="width:100%;min-width:340px;height:auto" role="img" aria-label="150岁健康活力轨迹">
      ${ticks}
      <line x1="${padL}" y1="${yOf(50)}" x2="${w - padR}" y2="${yOf(50)}" stroke="var(--border-card)" stroke-width="1" />
      <text x="${padL - 6}" y="${yOf(95)}" text-anchor="end" font-size="11" fill="var(--text-muted)">高活力</text>
      <text x="${padL - 6}" y="${yOf(50)}" text-anchor="end" font-size="11" fill="var(--text-muted)">自理线</text>
      <polyline points="${avgPts}" fill="none" stroke="var(--text-muted)" stroke-width="1.8" stroke-dasharray="5,4" opacity="0.7" />
      <polyline points="${projPts}" fill="none" stroke="#4f46e5" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" />
      <circle cx="${xOf(42)}" cy="${yOf(95)}" r="4" fill="#10b981" />
      <g font-size="11">
        <line x1="${padL + 8}" y1="10" x2="${padL + 26}" y2="10" stroke="#4f46e5" stroke-width="2.8" />
        <text x="${padL + 32}" y="14" fill="var(--text-main)">Project 150 路径</text>
        <line x1="${padL + 148}" y1="10" x2="${padL + 166}" y2="10" stroke="var(--text-muted)" stroke-width="1.8" stroke-dasharray="5,4" />
        <text x="${padL + 172}" y="14" fill="var(--text-muted)">常规衰老曲线</text>
      </g>
    </svg>
  `;
}

function renderLongevityIssue() {
  const tabsEl = $("lgIssueTabs");
  const bodyEl = $("lgIssueBody");
  const badgeEl = $("lgIssueBadge");
  if (!tabsEl || !bodyEl) return;

  const issue = LONGEVITY_WEEKLY_ISSUES[ACTIVE_LG_ISSUE_IDX] || LONGEVITY_WEEKLY_ISSUES[0];
  tabsEl.innerHTML = LONGEVITY_WEEKLY_ISSUES.map((it, idx) => `
    <button class="filter-pill ${idx === ACTIVE_LG_ISSUE_IDX ? "active" : ""}" data-lg-issue="${idx}" style="padding:3px 10px;font-size:11.5px">${it.label}</button>
  `).join("");
  if (badgeEl) badgeEl.textContent = issue.badge;

  bodyEl.innerHTML = `
    <div class="muted-meta" style="margin-bottom:4px">本期主题：<strong style="color:var(--text-main)">${issue.focus}</strong></div>
    <div class="lg-pillars-grid">
      <div class="lg-pillar-card">
        <div class="lg-pillar-title"><span>💻 工作与认知养护</span><span class="pill pill-blue-soft" style="font-size:10.5px;padding:1px 8px">投研 / 差旅</span></div>
        <ul class="lg-pillar-list">${issue.work.map((x) => `<li>• ${x}</li>`).join("")}</ul>
      </div>
      <div class="lg-pillar-card">
        <div class="lg-pillar-title"><span>🏋️ 健身与铁三长寿处方</span><span class="pill pill-green-soft" style="font-size:10.5px;padding:1px 8px">VO₂max / 护膝</span></div>
        <ul class="lg-pillar-list">${issue.fitness.map((x) => `<li>• ${x}</li>`).join("")}</ul>
      </div>
      <div class="lg-pillar-card">
        <div class="lg-pillar-title"><span>🛡️ 身体养护与抗炎基石</span><span class="pill pill-amber-soft" style="font-size:10.5px;padding:1px 8px">ApoB / 抗炎</span></div>
        <ul class="lg-pillar-list">${issue.maintenance.map((x) => `<li>• ${x}</li>`).join("")}</ul>
      </div>
    </div>
    <div class="lg-science-strip">
      <div class="wa-panel-title" style="margin:0">🧬 永生与抗衰前沿雷达（循证分级）</div>
      <div class="lg-science-grid">
        ${issue.science.map((s) => `
          <div class="lg-tier-box">
            <strong><span class="pill ${s.cls}" style="font-size:10.5px;padding:1px 7px">${s.tier}</span></strong>
            <div>${s.text}</div>
          </div>
        `).join("")}
      </div>
    </div>
  `;

  tabsEl.querySelectorAll("[data-lg-issue]").forEach((btn) => {
    btn.addEventListener("click", () => {
      ACTIVE_LG_ISSUE_IDX = Number(btn.dataset.lgIssue) || 0;
      renderLongevityIssue();
    });
  });
}

function renderLongevity(data) {
  const panel = $("tab-longevity");
  if (!panel) return;

  const st = loadLongevityState();
  const ath = data?.athletic?.top_cards || {};
  const bc = data?.overview?.body_composition?.latest || {};
  const inj = data?.overview?.injury_tracker || {};
  const rec = data?.overview?.recovery || {};
  const slp = data?.overview?.sleep || {};

  const vo2 = ath.primary_vo2max ? Number(ath.primary_vo2max) : 54.4;
  const strCnt = ath.strength_28d_count ?? 4;
  const strTarget = ath.strength_28d_target ?? 8;
  const bodyAge = bc.body_age ?? 38;
  const visceralFat = bc.visceral_fat ?? 9.0;
  const smKg = bc.skeletal_muscle_kg ?? 30.8;
  const lowImpact = inj.biomechanics?.low_impact_pct ?? 57;
  const rPain = inj.latest_log?.right_pain ?? 2;
  const lPain = inj.latest_log?.left_pain ?? 2;
  const sleepScore = slp.score ?? 74;
  const recPct = rec.pct ?? 74;

  const medDone = LONGEVITY_MED_TASKS.filter((t) => !!st.medical[t.id]).length;
  const totalHabitCells = LONGEVITY_HABITS.length * 7;
  let habitDone = 0;
  LONGEVITY_HABITS.forEach((h) => {
    for (let d = 0; d < 7; d++) {
      if (st.habits[`${h.id}_${d}`]) habitDone++;
    }
  });

  // Dynamic 6-axis longevity scores live-linked to PULSE metrics
  const cardioScore = Math.min(98, Math.round(72 + Math.max(0, vo2 - 42) * 1.7));
  const metabolicScore = Math.min(95, Math.round(86 - Math.max(0, visceralFat - 7) * 2.5));
  const lipidScore = 74;
  const muscleJointScore = Math.min(95, Math.round(58 + (Math.min(strCnt, strTarget) / Math.max(1, strTarget)) * 22 + Math.max(0, 4 - Math.max(rPain, lPain)) * 3));
  const screenScore = Math.min(96, 62 + medDone * 7);
  const recoveryInflamScore = Math.min(95, Math.round(sleepScore * 0.45 + recPct * 0.35 + (habitDone / totalHabitCells) * 18));
  const compositeScore = Math.round((cardioScore + metabolicScore + lipidScore + muscleJointScore + screenScore + recoveryInflamScore) / 6);

  if ($("lgCompositeBadge")) $("lgCompositeBadge").textContent = `长寿准备度 ${compositeScore} / 100`;
  if ($("lgBodyAgeBadge")) $("lgBodyAgeBadge").textContent = `实龄 42 岁 · 身体年龄 ${bodyAge} 岁（-${Math.max(0, 42 - bodyAge)}岁）`;
  if ($("ovLongevityBridgeMeta")) {
    $("ovLongevityBridgeMeta").textContent = `长寿准备度 ${compositeScore}/100 · P0 医疗闭环 ${medDone}/${LONGEVITY_MED_TASKS.length} · W01 创刊号已上线`;
  }

  // Hero 4 KPI Cards
  if ($("lgHeroKpis")) {
    $("lgHeroKpis").innerHTML = `
      <div class="lg-kpi-box accent-green">
        <div class="lg-kpi-label">VO₂max 心肺延寿护城河</div>
        <div class="lg-kpi-val-row">
          <span class="lg-kpi-val">${vo2.toFixed(1)}</span>
          <span class="pill pill-green-soft" style="font-size:10.5px;padding:1px 7px">${ath.vo2max_percentile || "前 5%"}</span>
        </div>
        <div class="lg-kpi-sub">骑行 ${ath.vo2max_cycling ? Number(ath.vo2max_cycling).toFixed(1) : "53.0"} · ECG 49 bpm 运动员心脏</div>
      </div>
      <div class="lg-kpi-box accent-amber">
        <div class="lg-kpi-label">力量 &amp; 骨骼肌防线（补强项）</div>
        <div class="lg-kpi-val-row">
          <span class="lg-kpi-val">${strCnt} / ${strTarget} 次</span>
          <span class="pill ${strCnt >= strTarget ? "pill-green-soft" : "pill-amber-soft"}" style="font-size:10.5px;padding:1px 7px">28天力量</span>
        </div>
        <div class="lg-kpi-sub">骨骼肌 ${smKg}kg · 躯干 ${bc.seg?.trunk_muscle ?? 6.8}kg · 内脏脂肪 ${visceralFat}</div>
      </div>
      <div class="lg-kpi-box accent-sky">
        <div class="lg-kpi-label">双膝百年保护指数</div>
        <div class="lg-kpi-val-row">
          <span class="lg-kpi-val">痛 ${lPain}/${rPain}</span>
          <span class="pill pill-blue-soft" style="font-size:10.5px;padding:1px 7px">无冲击 ${lowImpact}%</span>
        </div>
        <div class="lg-kpi-sub">右膝重点护栏 · 178+ 步频 / 90rpm / 禁蛙泳腿</div>
      </div>
      <div class="lg-kpi-box accent-indigo">
        <div class="lg-kpi-label">P0 医疗闭环 &amp; 本周微习惯</div>
        <div class="lg-kpi-val-row">
          <span class="lg-kpi-val">${medDone}/${LONGEVITY_MED_TASKS.length} · ${Math.round((habitDone / totalHabitCells) * 100)}%</span>
          <span class="pill pill-indigo-soft" style="font-size:10.5px;padding:1px 7px">持续复利</span>
        </div>
        <div class="lg-kpi-sub">首位：左甲状腺 4a 结节专科复评 + 双臂压差</div>
      </div>
    `;
  }

  // 6-Axis Radar
  renderLongevityRadarSvg([
    { label: "心肺储备", score: cardioScore },
    { label: "代谢血糖", score: metabolicScore },
    { label: "血管血脂", score: lipidScore },
    { label: "肌肉关节", score: muscleJointScore },
    { label: "早筛闭环", score: screenScore },
    { label: "恢复抗炎", score: recoveryInflamScore },
  ]);

  // Biomarker Comparison List
  const bioAll = buildLongevityBiomarkers(data);
  const renderBioList = () => {
    const bioEl = $("lgBiomarkerList");
    if (!bioEl) return;
    const list = ACTIVE_LG_BIO_FILTER === "all" ? bioAll : bioAll.filter((b) => b.cat === ACTIVE_LG_BIO_FILTER);
    bioEl.innerHTML = list.map((b) => {
      const pCls = b.cat === "p0" ? "pill-red-soft" : b.cat === "opt" ? "pill-amber-soft" : "pill-green-soft";
      return `
        <div class="lg-bio-item cat-${b.cat}">
          <div class="lg-bio-head">
            <strong>${b.name}</strong>
            <span class="pill ${pCls}" style="font-size:10.5px;padding:1px 7px">${b.badge}</span>
          </div>
          <div class="lg-bio-vals">
            <span>实测：<strong>${b.val}</strong></span>
            <span class="lg-opt-target">150岁标尺：${b.target}</span>
          </div>
          <div class="lg-bio-note">${b.note}</div>
        </div>
      `;
    }).join("");
  };
  renderBioList();

  if ($("lgBioFilters")) {
    $("lgBioFilters").querySelectorAll("[data-lg-filter]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.lgFilter === ACTIVE_LG_BIO_FILTER);
      btn.onclick = () => {
        ACTIVE_LG_BIO_FILTER = btn.dataset.lgFilter;
        $("lgBioFilters").querySelectorAll("[data-lg-filter]").forEach((b) => {
          b.classList.toggle("active", b.dataset.lgFilter === ACTIVE_LG_BIO_FILTER);
        });
        renderBioList();
      };
    });
  }

  // Weekly Issue
  renderLongevityIssue();

  // P0 Medical Checklist + Deep Tests
  if ($("lgMedProgressPill")) $("lgMedProgressPill").textContent = `已完成 ${medDone} / ${LONGEVITY_MED_TASKS.length}`;
  if ($("lgMedicalChecklist")) {
    $("lgMedicalChecklist").innerHTML = LONGEVITY_MED_TASKS.map((t) => {
      const checked = !!st.medical[t.id];
      const pCls = t.level === "red" ? "pill-red-soft" : t.level === "amber" ? "pill-amber-soft" : t.level === "green" ? "pill-green-soft" : "pill-blue-soft";
      return `
        <label class="lg-check-row ${checked ? "is-done" : ""}">
          <input type="checkbox" data-lg-med="${t.id}" ${checked ? "checked" : ""} />
          <div class="lg-check-body">
            <div class="mc-followup-head">
              <span class="lg-check-title">${t.title}</span>
              <span class="pill ${pCls}" style="font-size:10.5px;padding:1px 7px">${t.priority}</span>
            </div>
            <div class="lg-check-desc">${t.desc}</div>
          </div>
        </label>
      `;
    }).join("");

    $("lgMedicalChecklist").querySelectorAll("[data-lg-med]").forEach((cb) => {
      cb.addEventListener("change", (e) => {
        const cur = loadLongevityState();
        cur.medical[e.target.dataset.lgMed] = e.target.checked;
        saveLongevityState(cur);
        renderLongevity(STATE.data);
      });
    });
  }

  if ($("lgDeepTestsGrid")) {
    $("lgDeepTestsGrid").innerHTML = LONGEVITY_DEEP_TESTS.map((d) => `
      <div class="lg-deep-tile">
        <strong>${d.name}</strong>
        <div style="color:var(--indigo);font-weight:600;margin-bottom:2px">${d.target}</div>
        <div>${d.desc}</div>
      </div>
    `).join("");
  }

  // Weekly Habit Matrix
  if ($("lgHabitProgressPill")) $("lgHabitProgressPill").textContent = `${habitDone} / ${totalHabitCells}`;
  if ($("lgHabitTableBody")) {
    $("lgHabitTableBody").innerHTML = LONGEVITY_HABITS.map((h) => {
      const cells = Array.from({ length: 7 }, (_, d) => {
        const key = `${h.id}_${d}`;
        return `<td><input type="checkbox" data-lg-habit="${key}" ${st.habits[key] ? "checked" : ""} aria-label="${h.name} 周${d + 1}" /></td>`;
      }).join("");
      return `<tr><td>${h.name}</td>${cells}</tr>`;
    }).join("");

    $("lgHabitTableBody").querySelectorAll("[data-lg-habit]").forEach((cb) => {
      cb.addEventListener("change", (e) => {
        const cur = loadLongevityState();
        cur.habits[e.target.dataset.lgHabit] = e.target.checked;
        saveLongevityState(cur);
        renderLongevity(STATE.data);
      });
    });
  }

  // LEV Simulator Listeners (bind once)
  if (!LG_LISTENERS_BOUND) {
    ["lgSimLipid", "lgSimFit", "lgSimScreen", "lgSimRec", "lgSimTech"].forEach((id) => {
      const el = $(id);
      if (el) el.addEventListener("input", updateLongevitySimulator);
    });
    LG_LISTENERS_BOUND = true;
  }
  updateLongevitySimulator();
}

document.addEventListener("DOMContentLoaded", async () => {
  setupEventListeners();
  await loadDashboard();
  checkUrlParams();
});
