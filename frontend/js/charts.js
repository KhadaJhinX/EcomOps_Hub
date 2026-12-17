/* ============================================================
   手绘 SVG 图表库（浅色主题 · 无第三方依赖）
   ============================================================ */

const C = {
  text: "#1b2431",
  text2: "#475467",
  muted: "#8b95a5",
  grid: "#e4e8f0",
  primary: "#2f6feb",
  teal: "#0e9384",
  warn: "#d97706",
  purple: "#7c3aed",
  up: "#e5484d",
  down: "#16a34a",
  soft: "#fafbfd",
};

const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
  );
const niceMax = (v) => {
  if (v <= 0) return 10;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  const n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
};

/** GMV 柱 + 比率折线 组合图 */
export function comboChart({
  labels,
  bars,
  lines,
  height = 240,
  barName = "GMV",
  barColor = C.primary,
}) {
  const w = 780,
    hgt = height,
    pad = { t: 22, r: 46, b: 34, l: 56 };
  const iw = w - pad.l - pad.r,
    ih = hgt - pad.t - pad.b;
  if (!labels?.length) return `<div class="empty small">暂无数据</div>`;

  const bMax = niceMax(Math.max(...bars.map((b) => Number(b) || 0)));
  const lVals = lines.flatMap((l) =>
    l.data.map(Number).filter((v) => !Number.isNaN(v)),
  );
  const lMax = niceMax(Math.max(1, ...lVals));
  const n = labels.length;
  const step = iw / n;
  const bw = Math.min(46, step * 0.46);
  const yB = (v) => pad.t + ih - ((Number(v) || 0) / bMax) * ih;
  const yL = (v) => pad.t + ih - ((Number(v) || 0) / lMax) * ih;
  const xC = (i) => pad.l + step * i + step / 2;

  const parts = [
    `<svg viewBox="0 0 ${w} ${hgt}" xmlns="http://www.w3.org/2000/svg" font-family="system-ui,'PingFang SC','Microsoft YaHei',sans-serif">`,
  ];

  // 网格 + 左轴
  for (let i = 0; i <= 4; i++) {
    const v = (bMax / 4) * i;
    const y = yB(v);
    parts.push(
      `<line x1="${pad.l}" y1="${y.toFixed(1)}" x2="${pad.l + iw}" y2="${y.toFixed(1)}" stroke="${C.grid}" stroke-width="1"/>`,
    );
    parts.push(
      `<text x="${pad.l - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="${C.muted}">${v >= 10000 ? (v / 10000).toFixed(1) + "万" : Math.round(v)}</text>`,
    );
  }
  // 右轴
  for (let i = 0; i <= 4; i++) {
    const v = (lMax / 4) * i;
    const y = yL(v);
    parts.push(
      `<text x="${pad.l + iw + 8}" y="${(y + 4).toFixed(1)}" font-size="10" fill="${C.muted}">${v.toFixed(1)}</text>`,
    );
  }

  // 柱
  bars.forEach((b, i) => {
    const y = yB(b);
    const hh = Math.max(1, pad.t + ih - y);
    parts.push(
      `<rect x="${(xC(i) - bw / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${hh.toFixed(1)}" rx="4" fill="${barColor}" opacity="0.16"/>`,
    );
    parts.push(
      `<rect x="${(xC(i) - bw / 2).toFixed(1)}" y="${(y + hh * 0.55).toFixed(1)}" width="${bw.toFixed(1)}" height="${(hh * 0.45).toFixed(1)}" rx="0" fill="${barColor}" opacity="0.75"/>`,
    );
    parts.push(
      `<text x="${xC(i).toFixed(1)}" y="${(y - 6).toFixed(1)}" text-anchor="middle" font-size="10.5" fill="${C.text2}" font-weight="600">${Number(b) >= 10000 ? (Number(b) / 10000).toFixed(1) + "万" : Math.round(Number(b))}</text>`,
    );
  });

  // 折线
  lines.forEach((l) => {
    const pts = l.data.map((v, i) => [xC(i), yL(v)]);
    parts.push(
      `<polyline points="${pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ")}" fill="none" stroke="${l.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`,
    );
    pts.forEach((p) =>
      parts.push(
        `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3.2" fill="#fff" stroke="${l.color}" stroke-width="2"/>`,
      ),
    );
  });

  // X 轴标签
  labels.forEach((lb, i) => {
    parts.push(
      `<text x="${xC(i).toFixed(1)}" y="${(pad.t + ih + 18).toFixed(1)}" text-anchor="middle" font-size="10" fill="${C.muted}">${esc(lb)}</text>`,
    );
  });
  parts.push("</svg>");

  const legend = `<div class="legend mt8">
    <span><i style="background:${barColor}"></i>${esc(barName)}（柱，左轴）</span>
    ${lines.map((l) => `<span><i style="background:${l.color}"></i>${esc(l.name)}（线，右轴）</span>`).join("")}
  </div>`;
  return `<div class="chart-box">${parts.join("")}</div>${legend}`;
}

/** 目标 vs 实际 分组条形图 */
export function groupedBarChart({ labels, series, height = 230, unit = "" }) {
  const w = 720,
    hgt = height,
    pad = { t: 24, r: 16, b: 40, l: 62 };
  const iw = w - pad.l - pad.r,
    ih = hgt - pad.t - pad.b;
  const all = series.flatMap((s) => s.data.map((v) => Number(v) || 0));
  const max = niceMax(Math.max(1, ...all));
  const n = labels.length;
  const step = iw / n;
  const gw = Math.min(step * 0.62, 96);
  const bw = gw / series.length;
  const y = (v) => pad.t + ih - ((Number(v) || 0) / max) * ih;
  const parts = [
    `<svg viewBox="0 0 ${w} ${hgt}" xmlns="http://www.w3.org/2000/svg" font-family="system-ui,'PingFang SC','Microsoft YaHei',sans-serif">`,
  ];

  for (let i = 0; i <= 4; i++) {
    const v = (max / 4) * i,
      yy = y(v);
    parts.push(
      `<line x1="${pad.l}" y1="${yy.toFixed(1)}" x2="${pad.l + iw}" y2="${yy.toFixed(1)}" stroke="${C.grid}"/>`,
    );
    parts.push(
      `<text x="${pad.l - 8}" y="${(yy + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="${C.muted}">${v >= 10000 ? (v / 10000).toFixed(1) + "万" : Math.round(v)}</text>`,
    );
  }
  labels.forEach((lb, i) => {
    const cx = pad.l + step * i + step / 2;
    series.forEach((s, si) => {
      const v = Number(s.data[i]) || 0;
      const yy = y(v),
        hh = Math.max(1, pad.t + ih - yy);
      const x = cx - gw / 2 + si * bw;
      parts.push(
        `<rect x="${x.toFixed(1)}" y="${yy.toFixed(1)}" width="${(bw - 4).toFixed(1)}" height="${hh.toFixed(1)}" rx="3" fill="${s.color}" opacity="${si === 0 ? 0.42 : 0.92}"/>`,
      );
      parts.push(
        `<text x="${(x + (bw - 4) / 2).toFixed(1)}" y="${(yy - 5).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="${C.text2}">${v >= 10000 ? (v / 10000).toFixed(1) + "万" : v % 1 ? v.toFixed(2) : Math.round(v)}</text>`,
      );
    });
    parts.push(
      `<text x="${cx.toFixed(1)}" y="${(pad.t + ih + 18).toFixed(1)}" text-anchor="middle" font-size="10.5" fill="${C.text2}">${esc(lb)}</text>`,
    );
  });
  parts.push("</svg>");
  return `<div class="chart-box">${parts.join("")}</div>
    <div class="legend mt8">${series.map((s) => `<span><i style="background:${s.color};opacity:${s.data === series[0].data ? 0.5 : 0.92}"></i>${esc(s.name)}</span>`).join("")}</div>`;
}

/** 价格带定位尺：本品与竞品在同一价格轴上的位置 */
export function priceScaleChart({
  selfPrice,
  selfLabel,
  competitors = [],
  band = "",
}) {
  const w = 720,
    h = 132;
  const prices = [
    Number(selfPrice) || 0,
    ...competitors.map((c) => Number(c.price) || 0),
  ].filter((v) => v > 0);
  if (!prices.length) return `<div class="empty small">暂无价格数据</div>`;
  const lo = Math.max(0, Math.floor((Math.min(...prices) * 0.82) / 10) * 10);
  const hi = Math.ceil((Math.max(...prices) * 1.12) / 10) * 10;
  const pad = { l: 30, r: 30 };
  const x = (v) =>
    pad.l + ((Number(v) - lo) / (hi - lo || 1)) * (w - pad.l - pad.r);
  const parts = [
    `<svg viewBox="0 0 ${w} ${h}" xmlns="http://www.w3.org/2000/svg" font-family="system-ui,'PingFang SC','Microsoft YaHei',sans-serif">`,
  ];
  const axisY = 74;
  parts.push(
    `<line x1="${pad.l}" y1="${axisY}" x2="${w - pad.r}" y2="${axisY}" stroke="${C.grid}" stroke-width="3" stroke-linecap="round"/>`,
  );
  for (let i = 0; i <= 5; i++) {
    const v = lo + ((hi - lo) / 5) * i;
    const xx = x(v);
    parts.push(
      `<line x1="${xx.toFixed(1)}" y1="${axisY - 5}" x2="${xx.toFixed(1)}" y2="${axisY + 5}" stroke="#cbd3e0"/>`,
    );
    parts.push(
      `<text x="${xx.toFixed(1)}" y="${axisY + 22}" text-anchor="middle" font-size="10" fill="${C.muted}">¥${Math.round(v)}</text>`,
    );
  }
  // 竞品标记
  competitors.forEach((c, i) => {
    const xx = x(c.price);
    const up = i % 2 === 0;
    const yy = up ? axisY - 30 - (i % 3) * 14 : axisY + 34 + (i % 3) * 14;
    parts.push(
      `<line x1="${xx.toFixed(1)}" y1="${axisY}" x2="${xx.toFixed(1)}" y2="${yy.toFixed(1)}" stroke="#cbd3e0" stroke-dasharray="3 3"/>`,
    );
    parts.push(
      `<circle cx="${xx.toFixed(1)}" cy="${yy.toFixed(1)}" r="4" fill="#fff" stroke="${C.muted}" stroke-width="2"/>`,
    );
    parts.push(
      `<text x="${xx.toFixed(1)}" y="${(yy + (up ? -9 : 15)).toFixed(1)}" text-anchor="middle" font-size="9.5" fill="${C.muted}">${esc((c.shop || c.name || "").slice(0, 8))} ¥${c.price}</text>`,
    );
  });
  // 本品
  const xs = x(selfPrice);
  parts.push(
    `<circle cx="${xs.toFixed(1)}" cy="${axisY}" r="9" fill="${C.up}" opacity="0.18"/>`,
  );
  parts.push(
    `<circle cx="${xs.toFixed(1)}" cy="${axisY}" r="5.5" fill="${C.up}"/>`,
  );
  parts.push(
    `<text x="${xs.toFixed(1)}" y="${axisY - 12}" text-anchor="middle" font-size="11.5" font-weight="700" fill="${C.up}">本品 ¥${selfPrice}</text>`,
  );
  if (band)
    parts.push(
      `<text x="${w - pad.r}" y="16" text-anchor="end" font-size="11" fill="${C.text2}">价格带 ${esc(band)}</text>`,
    );
  parts.push("</svg>");
  return `<div class="chart-box">${parts.join("")}</div>
    <div class="legend mt8"><span><i style="background:${C.up}"></i>本品价格</span><span><i style="background:#fff;box-shadow:inset 0 0 0 2px ${C.muted}"></i>竞品价格</span></div>`;
}

/** 迷你环形图 */
export function donutChart({
  items,
  size = 132,
  thickness = 16,
  centerLabel = "",
  centerValue = "",
}) {
  const total = items.reduce((s, i) => s + (Number(i.value) || 0), 0);
  const r = size / 2 - thickness / 2;
  const cx = size / 2,
    cy = size / 2;
  const parts = [
    `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" xmlns="http://www.w3.org/2000/svg">`,
  ];
  if (total <= 0) {
    parts.push(
      `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="#eef1f6" stroke-width="${thickness}"/>`,
    );
  } else {
    let acc = 0;
    const circ = 2 * Math.PI * r;
    items.forEach((it) => {
      const frac = (Number(it.value) || 0) / total;
      if (frac <= 0) return;
      const dash = frac * circ;
      parts.push(`<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${it.color}" stroke-width="${thickness}"
        stroke-dasharray="${dash.toFixed(2)} ${(circ - dash).toFixed(2)}"
        stroke-dashoffset="${(-acc * circ).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})" stroke-linecap="butt"/>`);
      acc += frac;
    });
  }
  parts.push(
    `<text x="${cx}" y="${cy - 2}" text-anchor="middle" font-size="19" font-weight="700" fill="${C.text}">${esc(centerValue)}</text>`,
  );
  parts.push(
    `<text x="${cx}" y="${cy + 15}" text-anchor="middle" font-size="10" fill="${C.muted}">${esc(centerLabel)}</text>`,
  );
  parts.push("</svg>");
  const legend = items
    .map(
      (i) =>
        `<span><i style="background:${i.color}"></i>${esc(i.label)} <b>${i.value}</b></span>`,
    )
    .join("");
  return `<div class="row" style="align-items:center;gap:18px">
    <div>${parts.join("")}</div><div class="legend" style="flex-direction:column;gap:7px">${legend}</div></div>`;
}

/**
 * 图表库：只放各视图实际渲染的图表类型。
 *   comboChart       折线+柱状组合（大盘指标走势）
 *   groupedBarChart  分组柱状（目标 vs 实际）
 *   priceScaleChart  价格带分布散点（本品与竞品对标）
 *   donutChart       环形占比
 */

function fmtInt(v) {
  const n = Number(v) || 0;
  return n.toLocaleString("zh-CN", { maximumFractionDigits: n % 1 ? 2 : 0 });
}

export const colors = C;
