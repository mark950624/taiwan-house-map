/* 台灣房價地圖 — 前端互動
 * 全台縣市 → 點擊平滑縮放 → 該縣市的鄉鎮市區
 * 依賴：d3 v7、topojson-client、data/taiwan-towns.js、data/price-data.js
 */
(() => {
  "use strict";

  // ---------------- 資料 ----------------
  const topo = window.TW_TOPO;
  // 房價資料：啟動時由 API.overview() 載入（有後端讀 /api/overview，沒有就讀 data/price-data.js）
  const PRICE = { counties: {}, towns: {} };
  const townDetailCache = new Map();

  const counties = topojson.feature(topo, topo.objects.counties).features;
  const towns = topojson.feature(topo, topo.objects.towns).features;
  const nation = topojson.feature(topo, topo.objects.nation);
  const frames = topojson.feature(topo, topo.objects.compBorders).features
    .filter(f => f.properties.BORDERLEVEL === "COUNTY" || f.properties.BORDERLEVEL === "TOWN");

  const REGION_OF = {
    "台北市": "北部", "新北市": "北部", "基隆市": "北部", "桃園市": "北部",
    "新竹市": "北部", "新竹縣": "北部", "宜蘭縣": "北部",
    "苗栗縣": "中部", "台中市": "中部", "彰化縣": "中部", "南投縣": "中部", "雲林縣": "中部",
    "嘉義市": "南部", "嘉義縣": "南部", "台南市": "南部", "高雄市": "南部", "屏東縣": "南部",
    "花蓮縣": "東部", "台東縣": "東部",
    "澎湖縣": "離島", "金門縣": "離島", "連江縣": "離島",
  };
  const REGIONS = ["北部", "中部", "南部", "東部", "離島"];
  const REGION_COLOR = {
    "北部": "#4b7fa8", "中部": "#4f8f78", "南部": "#b3824b", "東部": "#7d70ab", "離島": "#5a8d99",
  };
  const MUNICIPALITY = new Set(["台北市", "新北市", "桃園市", "台中市", "台南市", "高雄市"]);

  const townsByCounty = d3.group(towns, d => d.properties.COUNTYCODE);
  const townGeomsByCounty = d3.group(topo.objects.towns.geometries, g => g.properties.COUNTYCODE);
  const countyByCode = new Map(counties.map(c => [c.properties.COUNTYCODE, c]));

  // 依北到南排序（進場動畫用）
  const countyOrder = counties.slice().sort((a, b) =>
    REGIONS.indexOf(REGION_OF[a.properties.COUNTYNAME]) - REGIONS.indexOf(REGION_OF[b.properties.COUNTYNAME]));

  // ---------------- 房價色階（有資料才啟用） ----------------
  let hasCountyPrice = false, hasTownPrice = false;
  const priceInterp = d3.interpolateRgbBasis(["#24425c", "#3f7f8f", "#e9c46a", "#f08a4b", "#d9423a"]);
  const makeScale = values => {
    const ext = d3.extent(values);
    // 所有值都一樣（例如目前全部是 0）時，放在色階最低端
    return d3.scaleSequential(priceInterp).domain(ext[0] === ext[1] ? [ext[0], ext[0] + 1] : ext);
  };
  let countyPriceScale = null, townPriceScale = null;
  function setPriceData(data) {
    PRICE.counties = (data && data.counties) || {};
    PRICE.towns = (data && data.towns) || {};
    const cv = Object.values(PRICE.counties).filter(d => d && d.price != null);
    const tv = Object.values(PRICE.towns).filter(d => d && d.price != null);
    hasCountyPrice = cv.length > 0; hasTownPrice = tv.length > 0;
    countyPriceScale = hasCountyPrice ? makeScale(cv.map(d => d.price)) : null;
    townPriceScale = hasTownPrice ? makeScale(tv.map(d => d.price)) : null;
  }
  const NO_DATA = "#283441";

  const countyPrice = d => PRICE.counties[d.properties.COUNTYCODE];
  const townPrice = d => PRICE.towns[d.properties.TOWNCODE];

  const countyFill = d => {
    if (hasCountyPrice) { const p = countyPrice(d); return p ? countyPriceScale(p.price) : NO_DATA; }
    return REGION_COLOR[REGION_OF[d.properties.COUNTYNAME]];
  };
  const DIM_FILL = "#17212b";
  const darker = (c, k = 1.7) => d3.color(c).darker(k).formatHex();

  // ---------------- DOM ----------------
  const stage = document.getElementById("stage");
  const svg = d3.select("#map");
  const tooltip = document.getElementById("tooltip");
  const backBtn = document.getElementById("backBtn");

  const defs = svg.append("defs");
  const viewport = svg.append("g").attr("class", "viewport");
  const gFrames = viewport.append("g").attr("class", "frames");
  const gCountyBase = viewport.append("g");
  const gCountyTop = viewport.append("g");
  const gTownBase = viewport.append("g");
  const gTownTop = viewport.append("g");
  const gTransit = viewport.append("g").attr("class", "transit");
  const gCountyHit = viewport.append("g");
  const gTownHit = viewport.append("g");
  const gCountyLabel = viewport.append("g");
  const gTownLabel = viewport.append("g");
  const gStations = viewport.append("g").attr("class", "stations");
  const gStationLabel = viewport.append("g").attr("class", "station-labels");

  // ---------------- 投影 / 尺寸 ----------------
  const projection = d3.geoIdentity();
  const path = d3.geoPath(projection);
  let W = 0, H = 0, area = null; // area: 可用來放地圖的區域（扣掉上方標題列）

  function measure() {
    const r = stage.getBoundingClientRect();
    W = Math.max(320, r.width);
    H = Math.max(320, r.height);
    const top = W < 860 ? 64 : 76, pad = W < 860 ? 12 : 28, bottom = W < 860 ? 44 : 52;
    area = { x0: pad, y0: top, x1: W - pad, y1: H - bottom };
    svg.attr("viewBox", [0, 0, W, H]);
    projection.fitExtent([[area.x0, area.y0], [area.x1, area.y1]], nation);
  }

  // ---------------- 標籤位置（近似「最難到達點」，避免新北標到台北上） ----------------
  const labelCache = new Map();
  function labelPoint(feature, key) {
    if (labelCache.has(key)) return labelCache.get(key);
    const g = feature.geometry;
    const polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
    // 取面積最大的多邊形
    let best = polys[0], bestA = -1;
    for (const p of polys) { const a = Math.abs(d3.polygonArea(p[0])); if (a > bestA) { bestA = a; best = p; } }
    const [outer, ...holes] = best;
    const xs = outer.map(p => p[0]), ys = outer.map(p => p[1]);
    const x0 = d3.min(xs), x1 = d3.max(xs), y0 = d3.min(ys), y1 = d3.max(ys);
    const N = 22;
    let bestPt = d3.polygonCentroid(outer), bestD = -Infinity;
    const segDist = (px, py, ring) => {
      let m = Infinity;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [ax, ay] = ring[j], [bx, by] = ring[i];
        const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy;
        let t = L ? ((px - ax) * dx + (py - ay) * dy) / L : 0;
        t = Math.max(0, Math.min(1, t));
        const ex = ax + t * dx - px, ey = ay + t * dy - py;
        m = Math.min(m, ex * ex + ey * ey);
      }
      return m;
    };
    for (let i = 0; i <= N; i++) for (let j = 0; j <= N; j++) {
      const px = x0 + (x1 - x0) * i / N, py = y0 + (y1 - y0) * j / N;
      if (!d3.polygonContains(outer, [px, py])) continue;
      if (holes.some(h => d3.polygonContains(h, [px, py]))) continue;
      let dmin = segDist(px, py, outer);
      for (const h of holes) dmin = Math.min(dmin, segDist(px, py, h));
      if (dmin > bestD) { bestD = dmin; bestPt = [px, py]; }
    }
    labelCache.set(key, bestPt);
    return bestPt;
  }

  // ---------------- 狀態 ----------------
  const state = {
    mode: "country",       // country | county | town
    county: null,          // 目前縣市 feature
    town: null,            // 選取中的鄉鎮 feature
    hover: null,           // 目前浮起的 DOM path
    view: null,            // 目前視角 [cx, cy, w]
    k: 1,
  };

  // ---------------- 視角 / 縮放 ----------------
  const minSide = () => Math.min(area.x1 - area.x0, area.y1 - area.y0);
  const areaCenter = () => [(area.x0 + area.x1) / 2, (area.y0 + area.y1) / 2];

  function countryView() { const [cx, cy] = areaCenter(); return [cx, cy, minSide()]; }
  function featureView(f, maxK = 40, fill = 0.88) {
    const [[x0, y0], [x1, y1]] = path.bounds(f);
    const aw = area.x1 - area.x0, ah = area.y1 - area.y0;
    const k = Math.min(maxK, fill * Math.min(aw / (x1 - x0), ah / (y1 - y0)));
    return [(x0 + x1) / 2, (y0 + y1) / 2, minSide() / k];
  }
  // 區層級：地圖放在左側，右側留給資訊框
  function detailWidth() { return W < 860 ? 0 : Math.min(400, Math.max(320, W * 0.26)); }
  function townArea() {
    if (W < 860) return { x0: 8, x1: W - 8, y0: 56, y1: 56 + (H - 56) * 0.52 };
    return { x0: 12, x1: W - detailWidth() - 36, y0: 64, y1: H - 14 };
  }
  function countyArea() {
    return W < 860 ? { x0: 6, x1: W - 6, y0: 56, y1: H - 50 } : { x0: 16, x1: W - 16, y0: 62, y1: H - 14 };
  }
  // 把 feature 放大塞進指定的螢幕區域 a，並讓它的中心落在 a 的中心
  function fitView(f, a, maxK, fill) {
    const [[x0, y0], [x1, y1]] = path.bounds(f);
    const k = Math.min(maxK, fill * Math.min((a.x1 - a.x0) / (x1 - x0), (a.y1 - a.y0) / (y1 - y0)));
    const [acx, acy] = areaCenter(), lcx = (a.x0 + a.x1) / 2, lcy = (a.y0 + a.y1) / 2;
    return [(x0 + x1) / 2 + (acx - lcx) / k, (y0 + y1) / 2 + (acy - lcy) / k, minSide() / k];
  }
  const townView = t => fitView(t, townArea(), 1200, 1.0);
  const countyView = c => fitView(c, countyArea(), 100, 1.0);
  const baseViewK = () => minSide() / (state.mode === "town" ? townView(state.town) : state.mode === "county" ? countyView(state.county) : countryView())[2];
  function applyView(v) {
    const k = minSide() / v[2];
    const [acx, acy] = areaCenter();
    state.view = v; state.k = k;
    viewport.attr("transform", `translate(${acx - v[0] * k},${acy - v[1] * k}) scale(${k})`);
    svg.style("--lift", (6 / k).toFixed(4));
    gCountyLabel.selectAll("text").attr("font-size", 12 / k).style("stroke-width", 3 / k);
    layoutTownLabels(k);
    const town = state.mode === "town";
    gStations.selectAll("circle").attr("r", d =>
      (town ? (d.sys === "metro" ? 4 : 5) : (d.sys === "metro" ? 1.8 : 2.4)) / k);
    gStationLabel.selectAll("g.shield").attr("transform", d => `translate(${d.p[0]},${d.p[1]}) scale(${1 / k})`);
    gStationLabel.selectAll("text.st-label")
      .attr("font-size", 11.5 / k).style("stroke-width", 3 / k)
      .attr("x", d => projection(d.xy)[0] + 8 / k).attr("y", d => projection(d.xy)[1]);
  }

  // ---------------- 交通圖層：國道、台鐵、高鐵、捷運 ----------------
  const TRANSIT = window.TW_TRANSIT || { roads: [], lines: [], stations: [] };
  const SYS_LABEL = { hsr: "台灣高鐵", tra: "台鐵", metro: "捷運 / 輕軌" };
  const lineGen = d3.line();
  const lineD = pts => lineGen(pts.map(p => projection(p)));

  // 平面點在多邊形內（地圖座標已投影，不能用球面的 geoContains）
  function inFeature(pt, f) {
    const g = f.geometry, polys = g.type === "Polygon" ? [g.coordinates] : g.coordinates;
    return polys.some(([outer, ...holes]) =>
      d3.polygonContains(outer, pt) && !holes.some(h => d3.polygonContains(h, pt)));
  }
  const townBoxes = towns.map(t => {
    const ring = (t.geometry.type === "Polygon" ? [t.geometry.coordinates] : t.geometry.coordinates).flatMap(p => p[0]);
    return { t, x0: d3.min(ring, p => p[0]), x1: d3.max(ring, p => p[0]), y0: d3.min(ring, p => p[1]), y1: d3.max(ring, p => p[1]) };
  });
  TRANSIT.stations.forEach((s, i) => {
    s.id = i;
    const hit = townBoxes.find(b => s.xy[0] >= b.x0 && s.xy[0] <= b.x1 && s.xy[1] >= b.y0 && s.xy[1] <= b.y1 && inFeature(s.xy, b.t));
    s.town = hit ? hit.t.properties.TOWNCODE : null;
    s.lineLabel = s.sys === "hsr" ? "台灣高鐵" : s.sys === "tra" ? "台鐵 · " + s.lines.join("、") : s.lines.join("、");
    s.color = s.sys === "hsr" ? "#f47a20" : s.sys === "tra" ? "#dfe5eb" : s.color;
  });
  const stationsByTown = d3.group(TRANSIT.stations, s => s.town);
  const SYS_ORDER = { hsr: 0, tra: 1, metro: 2 };

  function drawTransit() {
    // 國道：深色外框 + 淺色內線
    gTransit.selectAll("path.tr-road-case").data(TRANSIT.roads).join("path")
      .attr("class", "tr-road-case").attr("d", d => lineD(d.c));
    gTransit.selectAll("path.tr-road").data(TRANSIT.roads).join("path")
      .attr("class", "tr-road").attr("d", d => lineD(d.c));
    // 台鐵：實線 + 虛線，經典鐵道樣式
    const tra = TRANSIT.lines.filter(l => l.sys === "tra");
    gTransit.selectAll("path.tr-tra").data(tra).join("path")
      .attr("class", "tr-tra").attr("d", d => lineD(d.c));
    gTransit.selectAll("path.tr-tra-tie").data(tra).join("path")
      .attr("class", "tr-tra-tie").attr("d", d => lineD(d.c));
    gTransit.selectAll("path.tr-metro").data(TRANSIT.lines.filter(l => l.sys === "metro")).join("path")
      .attr("class", "tr-metro").attr("d", d => lineD(d.c)).attr("stroke", d => d.color);
    gTransit.selectAll("path.tr-hsr").data(TRANSIT.lines.filter(l => l.sys === "hsr")).join("path")
      .attr("class", "tr-hsr").attr("d", d => lineD(d.c));

    // 車站：高鐵、台鐵畫在捷運上面
    const st = TRANSIT.stations.slice().sort((a, b) => SYS_ORDER[b.sys] - SYS_ORDER[a.sys]);
    gStations.selectAll("circle").data(st, d => d.id).join("circle")
      .attr("class", d => `st ${d.sys}`)
      .attr("data-id", d => d.id)
      .attr("cx", d => projection(d.xy)[0]).attr("cy", d => projection(d.xy)[1])
      .attr("stroke", d => d.color)
      .on("pointerenter", (e, d) => {
        unlift();
        const t = d.town && towns.find(t => t.properties.TOWNCODE === d.town);
        tooltip.innerHTML = `
          <div class="t-name">${d.name}${d.sys === "metro" ? "" : "站"}</div>
          <div class="t-eng"><span class="t-dot" style="background:${d.color}"></span>${d.lineLabel}</div>
          ${t ? `<div class="t-tip">${t.properties.COUNTYNAME} ${t.properties.TOWNNAME}</div>` : ""}`;
        tooltip.classList.add("show"); moveTooltip(e);
        d3.select(e.currentTarget).classed("hot", true);
      })
      .on("pointermove", moveTooltip)
      .on("pointerleave", e => { hideTooltip(); d3.select(e.currentTarget).classed("hot", false); })
      .on("click", e => e.stopPropagation());
  }

  // 區層級：只替這一區（含周邊一點）的車站放站名，並避開彼此重疊
  function layoutStationLabels() {
    if (state.mode !== "town") { gStationLabel.selectAll("*").remove(); return; }
    const k = state.k, [[x0, y0], [x1, y1]] = path.bounds(state.town);
    const padX = (x1 - x0) * 0.25, padY = (y1 - y0) * 0.25;
    const cand = TRANSIT.stations.filter(s => {
      const [x, y] = projection(s.xy);
      return x > x0 - padX && x < x1 + padX && y > y0 - padY && y < y1 + padY;
    }).sort((a, b) => (a.town === state.town.properties.TOWNCODE ? 0 : 1) - (b.town === state.town.properties.TOWNCODE ? 0 : 1)
      || SYS_ORDER[a.sys] - SYS_ORDER[b.sys]);
    const placed = [], out = [];
    for (const s of cand) {
      const [px, py] = projection(s.xy);
      const sx = px * k, sy = py * k, w = s.name.length * 12 + 6;
      // 同名而且很近的轉乘站（例如台北車站）只標一次
      if (out.some(o => o.name === s.name && Math.hypot(projection(o.xy)[0] * k - sx, projection(o.xy)[1] * k - sy) < 45)) continue;
      const box = { x0: sx + 6, x1: sx + 8 + w, y0: sy - 8, y1: sy + 8 };
      if (placed.some(b => !(box.x1 < b.x0 || box.x0 > b.x1 || box.y1 < b.y0 || box.y0 > b.y1))) continue;
      placed.push(box); out.push(s);
    }
    // 國道編號牌：每段國道取畫面內最靠近中心的一點
    const [cx, cy] = [(x0 + x1) / 2, (y0 + y1) / 2], shields = [];
    for (const r of TRANSIT.roads) {
      let best = null, bd = Infinity;
      for (let i = 0; i < r.c.length; i += 3) {
        const [x, y] = projection(r.c[i]);
        if (x < x0 - padX || x > x1 + padX || y < y0 - padY || y > y1 + padY) continue;
        const dd = Math.hypot(x - cx, y - cy); if (dd < bd) { bd = dd; best = [x, y]; }
      }
      if (best && !shields.some(s => s.ref === r.ref && Math.hypot(s.p[0] - best[0], s.p[1] - best[1]) * k < 200))
        shields.push({ ref: r.ref, name: r.name, p: best });
    }
    gStationLabel.selectAll("g.shield").data(shields).join(
      enter => { const g = enter.append("g").attr("class", "shield"); g.append("rect"); g.append("text"); return g; })
      .attr("transform", d => `translate(${d.p[0]},${d.p[1]}) scale(${1 / k})`)
      .call(g => g.select("text").text(d => /^\d/.test(d.ref) ? "國" + d.ref : d.ref).attr("y", 0.5))
      .call(g => g.select("rect").attr("x", d => -((/^\d/.test(d.ref) ? 1 : 0) + d.ref.length) * 6.5 - 6).attr("y", -9)
        .attr("width", d => ((/^\d/.test(d.ref) ? 1 : 0) + d.ref.length) * 13 + 12).attr("height", 18).attr("rx", 9));

    gStationLabel.selectAll("text.st-label").data(out, d => d.id).join(
      enter => enter.append("text").attr("class", "label st-label").style("opacity", 0)
        .call(e => e.transition().duration(350).style("opacity", 1)))
      .attr("data-sys", d => d.sys)
      .text(d => d.name)
      .attr("font-size", 11.5 / k).style("stroke-width", 3 / k)
      .attr("x", d => projection(d.xy)[0] + 8 / k).attr("y", d => projection(d.xy)[1]);
  }
  function flyTo(target, duration) {
    const from = state.view || target;
    const interp = d3.interpolateZoom(from, target);
    const dur = duration ?? Math.max(650, Math.min(1300, interp.duration * 0.9));
    return viewport.transition("fly").duration(dur).ease(d3.easeCubicInOut)
      .tween("view", () => t => applyView(interp(t)))
      .end().catch(() => {});
  }

  // ---------------- 繪製：縣市 ----------------
  function drawCounties() {
    gFrames.selectAll("path").data(frames).join("path")
      .attr("class", "inset-frame").attr("d", path);

    gCountyBase.selectAll("path").data(countyOrder, d => d.properties.COUNTYCODE).join("path")
      .attr("class", "base").attr("d", path)
      .attr("fill", d => darker(countyFill(d)));

    gCountyTop.selectAll("path").data(countyOrder, d => d.properties.COUNTYCODE).join("path")
      .attr("class", "piece county")
      .attr("data-code", d => d.properties.COUNTYCODE)
      .attr("d", path)
      .attr("fill", countyFill);

    gCountyHit.selectAll("path").data(countyOrder, d => d.properties.COUNTYCODE).join("path")
      .attr("class", "hit")
      .attr("d", path)
      .on("pointerenter", (e, d) => onCountyEnter(e, d))
      .on("pointermove", moveTooltip)
      .on("pointerleave", onLeave)
      .on("click", (e, d) => { e.stopPropagation(); enterCounty(d); });

    gCountyLabel.selectAll("text").data(counties, d => d.properties.COUNTYCODE).join("text")
      .attr("class", "label county-label")
      .attr("data-code", d => d.properties.COUNTYCODE)
      .text(d => d.properties.COUNTYNAME)
      .each(function (d) {
        const p = projection(labelPoint(d, "c" + d.properties.COUNTYCODE));
        d3.select(this).attr("x", p[0]).attr("y", p[1]);
      });
  }

  function introAnimation() {
    const tops = gCountyTop.selectAll("path"), bases = gCountyBase.selectAll("path");
    const labels = gCountyLabel.selectAll("text");
    tops.classed("pre", true); bases.classed("pre", true); labels.style("opacity", 0);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      tops.each(function (d, i) {
        const el = this, b = bases.nodes()[i];
        el.style.transitionDelay = b.style.transitionDelay = `${i * 45}ms`;
        el.classList.remove("pre"); b.classList.remove("pre");
        setTimeout(() => { el.style.transitionDelay = ""; b.style.transitionDelay = ""; }, i * 45 + 700);
      });
      labels.transition().delay(22 * 45 + 150).duration(500).style("opacity", 1);
    }));
  }

  // ---------------- 繪製：鄉鎮市區 ----------------
  function townColors(countyCode, baseColor) {
    const feats = townsByCounty.get(countyCode) || [];
    if (hasTownPrice) {
      return new Map(feats.map(f => { const p = townPrice(f); return [f.properties.TOWNCODE, p ? townPriceScale(p.price) : NO_DATA]; }));
    }
    // 用相鄰關係做簡單著色，讓相鄰行政區顏色不同
    const geoms = townGeomsByCounty.get(countyCode) || [];
    const nb = topojson.neighbors(geoms);
    const base = d3.hsl(baseColor);
    const shades = [
      d3.hsl(base.h, base.s, base.l),
      d3.hsl(base.h + 10, base.s * 0.85, base.l + 0.09),
      d3.hsl(base.h - 8, base.s * 1.05, base.l - 0.07),
      d3.hsl(base.h + 4, base.s * 0.7, base.l + 0.17),
      d3.hsl(base.h - 14, base.s * 0.9, base.l + 0.02),
    ].map(c => c.formatHex());
    const assigned = new Array(geoms.length).fill(-1);
    const order = d3.range(geoms.length).sort((a, b) => nb[b].length - nb[a].length);
    for (const i of order) {
      const used = new Set(nb[i].map(j => assigned[j]));
      let c = 0; while (used.has(c) && c < shades.length - 1) c++;
      assigned[i] = c;
    }
    return new Map(geoms.map((g, i) => [g.properties.TOWNCODE, shades[assigned[i]]]));
  }

  let townFill = new Map();
  function drawTowns(county, animate = true) {
    const code = county.properties.COUNTYCODE;
    const feats = (townsByCounty.get(code) || []).slice()
      .sort((a, b) => a.properties.TOWNCODE.localeCompare(b.properties.TOWNCODE));
    townFill = townColors(code, countyFill(county));
    const [ccx, ccy] = path.centroid(county);
    const [[bx0, by0], [bx1, by1]] = path.bounds(county);
    const maxD = Math.hypot(bx1 - bx0, by1 - by0) / 2 || 1;
    const delayOf = d => { const [x, y] = path.centroid(d); return Math.min(1, Math.hypot(x - ccx, y - ccy) / maxD) * 380; };

    const key = d => d.properties.TOWNCODE;
    const bases = gTownBase.selectAll("path").data(feats, key).join("path")
      .attr("class", "base").attr("d", path)
      .attr("fill", d => darker(townFill.get(key(d))));
    const tops = gTownTop.selectAll("path").data(feats, key).join("path")
      .attr("class", "piece town")
      .attr("data-code", key)
      .attr("d", path)
      .attr("fill", d => townFill.get(key(d)));
    gTownHit.selectAll("path").data(feats, key).join("path")
      .attr("class", "hit")
      .attr("d", path)
      .on("pointerenter", (e, d) => onTownEnter(e, d))
      .on("pointermove", moveTooltip)
      .on("pointerleave", onLeave)
      .on("click", (e, d) => { e.stopPropagation(); selectTown(d); });

    // 標籤（太小的區不顯示，滑過去看 tooltip）
    gTownLabel.selectAll("text").data(feats, key).join("text")
      .attr("class", "label town-label")
      .attr("data-code", key)
      .text(d => d.properties.TOWNNAME)
      .each(function (d) {
        const p = projection(labelPoint(d, "t" + key(d)));
        d3.select(this).attr("x", p[0]).attr("y", p[1]);
      })
      .style("opacity", 0)
      .transition().delay(animate ? 650 : 0).duration(450).style("opacity", 1);
    layoutTownLabels(minSide() / countyView(county)[2]);

    if (animate) {
      tops.classed("pre", true); bases.classed("pre", true);
      requestAnimationFrame(() => requestAnimationFrame(() => {
        tops.each(function (d) {
          const delay = 260 + delayOf(d);
          const b = bases.filter(x => key(x) === key(d)).node();
          this.style.transitionDelay = `${delay}ms`; if (b) b.style.transitionDelay = `${delay}ms`;
          this.classList.remove("pre"); if (b) b.classList.remove("pre");
          const el = this;
          setTimeout(() => { el.style.transitionDelay = ""; if (b) b.style.transitionDelay = ""; }, delay + 600);
        });
      }));
    }
  }

  // 區名排版：依區在螢幕上的大小決定字級（10–15px），大區優先，互相重疊的小區名稱先隱藏
  const townBoundsCache = new Map();
  const townBounds = d => {
    const c = d.properties.TOWNCODE;
    if (!townBoundsCache.has(c)) townBoundsCache.set(c, path.bounds(d));
    return townBoundsCache.get(c);
  };
  function layoutTownLabels(k) {
    const texts = gTownLabel.selectAll("text");
    if (texts.empty()) return;
    const items = [];
    texts.each(function (d) {
      const [[x0, y0], [x1, y1]] = townBounds(d);
      const bw = (x1 - x0) * k, bh = (y1 - y0) * k;
      const fs = Math.max(10, Math.min(15, Math.min(bw, bh) / 5.5));
      const p = projection(labelPoint(d, "t" + d.properties.TOWNCODE));
      const tw = d.properties.TOWNNAME.length * fs * 1.05 + 4;
      items.push({ el: this, d, fs, area: bw * bh, x: p[0] * k, y: p[1] * k, tw, th: fs * 1.25,
        fits: bw > tw * 0.75 && bh > fs * 1.2 });
    });
    items.sort((a, b) => b.area - a.area);
    const placed = [];
    const curCode = state.town && state.town.properties.TOWNCODE;
    for (const it of items) {
      let show = it.fits && it.d.properties.TOWNCODE !== curCode;
      if (show) {
        const b = { x0: it.x - it.tw / 2, x1: it.x + it.tw / 2, y0: it.y - it.th / 2, y1: it.y + it.th / 2 };
        if (placed.some(q => !(b.x1 < q.x0 || b.x0 > q.x1 || b.y1 < q.y0 || b.y0 > q.y1))) show = false;
        else placed.push(b);
      }
      it.el.setAttribute("display", show ? "inline" : "none");
      if (show) { it.el.setAttribute("font-size", it.fs / k); it.el.style.strokeWidth = 3 / k; }
    }
  }

  function clearTowns() {
    const sel = [gTownBase, gTownTop, gTownHit, gTownLabel].map(g => g.selectAll("*"));
    sel[2].remove();
    sel[3].interrupt().remove();
    sel[0].style("opacity", 0); sel[1].style("opacity", 0);
    setTimeout(() => { sel[0].remove(); sel[1].remove(); }, 450);
  }

  // ---------------- 浮起效果 ----------------
  function lift(el) {
    if (state.hover === el) return;
    unlift();
    if (!el) return;
    state.hover = el;
    el.parentNode.appendChild(el); // 移到最上層，浮起時蓋住鄰居
    try { // 越小的區浮起時放越大，方便辨認
      const bb = el.getBBox(), side = Math.min(bb.width, bb.height) * state.k;
      el.style.setProperty("--ls", Math.max(1.015, Math.min(1.14, 1 + 9 / Math.max(side, 1))).toFixed(3));
    } catch (e) {}
    requestAnimationFrame(() => { if (state.hover === el) el.classList.add("lift"); });
  }
  function unlift() {
    if (state.hover) state.hover.classList.remove("lift");
    state.hover = null;
  }
  const countyEl = code => gCountyTop.select(`[data-code="${code}"]`).node();
  const townEl = code => gTownTop.select(`[data-code="${code}"]`).node();

  // ---------------- Tooltip ----------------
  const fmtPrice = p => (p && p.price != null) ? p.price.toFixed(1) : "—";
  const fmtChange = p => (p && p.change != null) ? `${p.change > 0 ? "+" : ""}${p.change.toFixed(1)}%` : "—";

  function showTooltip(e, name, eng, p, tip) {
    tooltip.innerHTML = `
      <div class="t-name">${name}</div>
      <div class="t-eng">${eng}</div>
      <div class="t-row"><span>每坪均價</span><b>${fmtPrice(p)}${p ? " 萬" : ""}</b></div>
      ${tip ? `<div class="t-tip">${tip}</div>` : ""}`;
    tooltip.classList.add("show");
    moveTooltip(e);
  }
  function moveTooltip(e) {
    tooltip.style.left = e.clientX + "px";
    tooltip.style.top = e.clientY + "px";
  }
  function hideTooltip() { tooltip.classList.remove("show"); }

  // ---------------- 事件 ----------------
  const isCurTown = d => state.town && state.town.properties.TOWNCODE === d.properties.TOWNCODE;
  function onCountyEnter(e, d) {
    const code = d.properties.COUNTYCODE;
    if (state.mode !== "country" && state.county && state.county.properties.COUNTYCODE === code) return;
    lift(countyEl(code));
    syncListHover(code);
    showTooltip(e, d.properties.COUNTYNAME, d.properties.COUNTYENG, countyPrice(d),
      state.mode === "country" ? "點擊查看各區" : "點擊切換到此縣市");
  }
  function onTownEnter(e, d) {
    if (isCurTown(d)) { unlift(); hideTooltip(); return; } // 目前這一區不浮起，避免擋住路線
    lift(townEl(d.properties.TOWNCODE));
    syncListHover(d.properties.TOWNCODE);
    showTooltip(e, d.properties.TOWNNAME, d.properties.TOWNENG, townPrice(d),
      state.mode === "town" ? "點擊切換到此區" : "點擊放大此區");
  }
  function onLeave() { unlift(); hideTooltip(); syncListHover(null); }

  // ---------------- 手動縮放與平移 ----------------
  const stageRect = () => stage.getBoundingClientRect();
  function zoomAt(px, py, factor) {
    if (state.mode === "country" || !state.view) return;
    viewport.interrupt("fly");
    const base = baseViewK(), k0 = state.k;
    const k1 = Math.max(base * 0.8, Math.min(base * (state.mode === "town" ? 6 : 12), k0 * factor));
    const [acx, acy] = areaCenter(), [cx, cy] = state.view;
    const mx = (px - (acx - cx * k0)) / k0, my = (py - (acy - cy * k0)) / k0; // 游標下的地圖座標
    applyView([mx + (acx - px) / k1, my + (acy - py) / k1, minSide() / k1]);
    relayoutSoon();
  }
  function panBy(dx, dy) {
    if (state.mode === "country" || !state.view) return;
    viewport.interrupt("fly");
    const [cx, cy, w] = state.view;
    applyView([cx - dx / state.k, cy - dy / state.k, w]);
    relayoutSoon();
  }
  let relayoutTimer;
  function relayoutSoon() { clearTimeout(relayoutTimer); relayoutTimer = setTimeout(layoutStationLabels, 140); }

  svg.node().addEventListener("wheel", e => {
    if (state.mode === "country") return;
    e.preventDefault();
    const r = stageRect();
    zoomAt(e.clientX - r.left, e.clientY - r.top, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018)));
  }, { passive: false });

  const pointers = new Map();
  let dragMoved = false, pinchDist = 0, suppressClick = false;
  svg.node().addEventListener("pointerdown", e => {
    if (state.mode === "country" || (e.pointerType === "mouse" && e.button !== 0)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    dragMoved = false;
    if (pointers.size === 2) { const [a, b] = [...pointers.values()]; pinchDist = Math.hypot(a.x - b.x, a.y - b.y); }
  });
  window.addEventListener("pointermove", e => {
    const prev = pointers.get(e.pointerId);
    if (!prev) return;
    const cur = { x: e.clientX, y: e.clientY };
    if (pointers.size === 1) {
      if (!dragMoved && Math.hypot(cur.x - prev.x, cur.y - prev.y) < 5) return;
      if (!dragMoved) { dragMoved = true; stage.classList.add("panning"); unlift(); hideTooltip(); }
      panBy(cur.x - prev.x, cur.y - prev.y);
      pointers.set(e.pointerId, cur);
    } else if (pointers.size === 2) {
      pointers.set(e.pointerId, cur);
      const [a, b] = [...pointers.values()], d = Math.hypot(a.x - b.x, a.y - b.y), r = stageRect();
      if (pinchDist) zoomAt((a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top, d / pinchDist);
      pinchDist = d; dragMoved = true;
    }
  });
  const endPointer = e => {
    if (!pointers.delete(e.pointerId)) return;
    if (pointers.size < 2) pinchDist = 0;
    if (!pointers.size) { stage.classList.remove("panning"); if (dragMoved) { suppressClick = true; setTimeout(() => suppressClick = false, 50); } }
  };
  window.addEventListener("pointerup", endPointer);
  window.addEventListener("pointercancel", endPointer);
  // 拖曳結束時不要觸發點擊（避免拖完就切換區或返回）
  svg.node().addEventListener("click", e => { if (suppressClick) { e.stopPropagation(); e.preventDefault(); suppressClick = false; } }, true);

  document.getElementById("zoomIn").addEventListener("click", () => zoomAt(...areaCenterOfFocus(), 1.6));
  document.getElementById("zoomOut").addEventListener("click", () => zoomAt(...areaCenterOfFocus(), 1 / 1.6));
  document.getElementById("zoomReset").addEventListener("click", () => {
    if (state.mode === "town") flyTo(townView(state.town)).then(layoutStationLabels);
    else if (state.mode === "county") flyTo(countyView(state.county));
  });
  function areaCenterOfFocus() {
    const a = state.mode === "town" ? townArea() : countyArea();
    return [(a.x0 + a.x1) / 2, (a.y0 + a.y1) / 2];
  }

  // 返回上一層：區 → 縣市 → 全台
  function goUp() { if (state.mode === "town") leaveTown(); else if (state.mode === "county") goCountry(); }
  svg.on("click", goUp);
  backBtn.addEventListener("click", goUp);
  document.addEventListener("keydown", e => { if (e.key === "Escape") goUp(); });

  function setStageMode() {
    stage.classList.toggle("is-county", state.mode !== "country");
    stage.classList.toggle("is-town", state.mode === "town");
    $("backLabel").textContent = state.mode === "town" ? state.county.properties.COUNTYNAME : "全台";
    $("transitLegend").hidden = state.mode === "country";
    if (state.mode === "town") renderDetail(); else detail.classList.remove("open");
  }

  // ---------------- 區層級右側資訊框 ----------------
  const detail = document.getElementById("detail");
  detail.querySelectorAll(".acc-head").forEach(btn => btn.addEventListener("click", e => {
    e.stopPropagation();
    const acc = btn.closest(".acc"), open = !acc.classList.contains("expanded");
    acc.classList.toggle("expanded", open);
    btn.setAttribute("aria-expanded", open);
  }));
  detail.addEventListener("click", e => e.stopPropagation());
  ["pointerdown", "wheel"].forEach(t => detail.addEventListener(t, e => e.stopPropagation()));

  const esc = v => String(v ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const emptyState = (msg) => `<p class="acc-empty">${msg}</p>`;
  const LOADING = `<div class="acc-loading"><span></span><span></span><span></span></div>`;
  const FAILED = `<p class="acc-empty acc-error">資料讀取失敗，請稍後再試。</p>`;
  const WAKING = `<div class="acc-waking"><div class="acc-loading"><span></span><span></span><span></span></div><p>伺服器喚醒中，約需 1 分鐘…</p></div>`;

  // 進入區時：先用總覽資料畫出來，再向 API 要這一區的完整資料（政策、建案、預測）
  function renderDetail() {
    const code = state.town.properties.TOWNCODE;
    const cached = townDetailCache.get(code);
    fillDetail(cached || null, !cached);
    detail.classList.remove("open"); void detail.offsetWidth; detail.classList.add("open");
    if (cached) return;
    API.townDetail(code, {
      onSlow: () => { // 伺服器可能在休眠，把「讀取中」換成喚醒提示
        if (!state.town || state.town.properties.TOWNCODE !== code) return;
        detail.querySelectorAll(".acc-loading").forEach(el => { el.outerHTML = WAKING; });
        detail.querySelectorAll(".acc-sum").forEach(el => { if (el.textContent === "讀取中…") el.textContent = "喚醒中…"; });
      },
    }).then(d => {
      townDetailCache.set(code, d || {});
      if (state.town && state.town.properties.TOWNCODE === code) fillDetail(d || {}, false);
    }).catch(err => {
      console.warn("[API] 讀取區資料失敗", err);
      if (state.town && state.town.properties.TOWNCODE === code) fillDetail({}, false, true);
    });
  }

  function fillDetail(extra, loading, failed) {
    const t = state.town.properties, c = state.county.properties;
    const info = Object.assign({}, PRICE.towns[t.TOWNCODE] || {}, extra || {});
    const cInfo = PRICE.counties[c.COUNTYCODE] || {};
    detail.style.setProperty("--detail-w", detailWidth() + "px");

    // 1. 當前價格
    const hasP = info.price != null;
    const ch = info.change;
    const cmp = hasP && cInfo.price ? ((info.price / cInfo.price - 1) * 100) : null;
    $("accPriceSummary").textContent = hasP ? `${info.price.toFixed(1)} 萬/坪` : loading ? "讀取中…" : "尚無資料";
    $("accPrice").innerHTML = hasP ? `
      <div class="kv-grid">
        <div class="kv"><span>每坪均價</span><b>${info.price.toFixed(1)}<small> 萬</small></b></div>
        <div class="kv"><span>近一年漲跌</span><b class="${ch > 0 ? "up" : ch < 0 ? "down" : ""}">${ch != null ? (ch > 0 ? "+" : "") + ch.toFixed(1) + "%" : "—"}</b></div>
        <div class="kv"><span>${esc(c.COUNTYNAME)}均價</span><b>${cInfo.price != null ? cInfo.price.toFixed(1) + "<small> 萬</small>" : "—"}</b></div>
        <div class="kv"><span>相對全市</span><b class="${cmp > 0 ? "up" : cmp < 0 ? "down" : ""}">${cmp != null ? (cmp > 0 ? "+" : "") + cmp.toFixed(1) + "%" : "—"}</b></div>
      </div>
      ${info.updated ? `<p class="acc-note">資料時間：${esc(info.updated)}</p>` : ""}`
      : loading ? LOADING : failed ? FAILED
      : emptyState(`${esc(t.TOWNNAME)}的房價資料尚未串接。<br>後端 <code>/api/towns/${t.TOWNCODE}</code> 回傳 <code>price</code> 後會顯示在這裡。`);

    // 2. 適用政策
    const pol = info.policies || [];
    $("accPolicySummary").textContent = pol.length ? `${pol.length} 項` : loading ? "讀取中…" : "尚無資料";
    $("accPolicy").innerHTML = pol.length
      ? `<ul class="acc-list">${pol.map(p => `<li><b>${esc(p.title)}</b>${p.desc ? `<span>${esc(p.desc)}</span>` : ""}</li>`).join("")}</ul>`
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會列出適用此區的房市政策，例如信用管制、囤房稅、青年購屋貸款、都更與危老條例等。");

    // 3. 相關建案
    const prj = info.projects || [];
    $("accProjectSummary").textContent = prj.length ? `${prj.length} 案` : loading ? "讀取中…" : "尚無資料";
    $("accProject").innerHTML = prj.length
      ? `<ul class="acc-list">${prj.map(p => `<li><b>${esc(p.name)}</b>${p.desc ? `<span>${esc(p.desc)}</span>` : ""}</li>`).join("")}</ul>`
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會列出此區的重大建設與建案，例如捷運新線、重劃區、社會住宅、科學園區等。");

    // 4. 走勢預測
    const fc = info.forecast;
    $("accForecastSummary").textContent = fc && fc.label ? fc.label : loading ? "讀取中…" : "尚無資料";
    $("accForecast").innerHTML = fc
      ? `${fc.text ? `<p class="acc-text">${esc(fc.text)}</p>` : ""}${fc.history ? sparkline(fc.history, fc.predict || []) : ""}`
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會顯示依歷史價格、建設與政策推估的未來房價走勢。");

  }

  // 小型走勢圖：history 為歷史每坪價，predict 為預測值（虛線）
  function sparkline(hist, pred) {
    const all = hist.concat(pred), w = 300, h = 90, pad = 8;
    const x = d3.scaleLinear().domain([0, all.length - 1]).range([pad, w - pad]);
    const y = d3.scaleLinear().domain(d3.extent(all)).nice().range([h - pad, pad]);
    const line = d3.line().x((d, i) => x(i)).y(d => y(d)).curve(d3.curveMonotoneX);
    const predPts = pred.length ? [hist[hist.length - 1], ...pred] : [];
    return `<svg class="spark" viewBox="0 0 ${w} ${h}">
      <path d="${line(hist)}" class="spark-hist"/>
      ${predPts.length ? `<path d="${d3.line().x((d, i) => x(hist.length - 1 + i)).y(d => y(d)).curve(d3.curveMonotoneX)(predPts)}" class="spark-pred"/>` : ""}
    </svg>`;
  }

  // ---------------- 模式切換 ----------------
  async function enterCounty(county) {
    const code = county.properties.COUNTYCODE;
    if (state.mode === "county" && state.county && state.county.properties.COUNTYCODE === code) return;
    unlift(); hideTooltip();
    const switching = state.mode !== "country";
    state.mode = "county"; state.county = county; state.town = null;
    setStageMode();
    layoutStationLabels();

    if (switching) clearTowns();

    // 其他縣市變暗；目前縣市的頂面淡出，換成各區
    gCountyTop.selectAll("path")
      .classed("selected", false)
      .attr("fill", d => d.properties.COUNTYCODE === code ? countyFill(d) : DIM_FILL)
      .style("opacity", d => d.properties.COUNTYCODE === code ? 0 : 1);
    gCountyBase.selectAll("path")
      .attr("fill", d => darker(DIM_FILL, 0.9))
      .style("opacity", d => d.properties.COUNTYCODE === code ? 0 : 1);
    gCountyHit.selectAll("path").classed("off", d => d.properties.COUNTYCODE === code);
    gCountyLabel.selectAll("text").transition().duration(300).style("opacity", 0);
    gFrames.selectAll("path").style("opacity", 0.35);

    drawTowns(county, true);
    renderPanel();
    await flyTo(countyView(county));
  }

  async function goCountry() {
    if (state.mode === "country") return;
    unlift(); hideTooltip();
    state.mode = "country"; state.county = null; state.town = null;
    setStageMode();
    layoutStationLabels();
    clearTowns();
    gCountyTop.selectAll("path").attr("fill", countyFill).style("opacity", 1);
    gCountyBase.selectAll("path").attr("fill", d => darker(countyFill(d))).style("opacity", 1);
    gCountyHit.selectAll("path").classed("off", false);
    gFrames.selectAll("path").style("opacity", 1);
    renderPanel();
    await flyTo(countryView());
    gCountyLabel.selectAll("text").transition().duration(400).style("opacity", 1);
  }

  // 點區：放大到這一區，顯示路線與站名
  async function selectTown(d) {
    if (isCurTown(d)) return;
    unlift(); hideTooltip();
    state.mode = "town"; state.town = d;
    setStageMode();
    markTowns();
    gStationLabel.selectAll("*").remove();
    renderPanel();
    await flyTo(townView(d));
    if (state.town === d) layoutStationLabels();
  }

  async function leaveTown() {
    if (state.mode !== "town") return;
    unlift(); hideTooltip();
    state.mode = "county"; state.town = null;
    setStageMode();
    markTowns();
    layoutStationLabels();
    renderPanel();
    await flyTo(countyView(state.county));
  }

  function markTowns() {
    const code = state.town && state.town.properties.TOWNCODE;
    const sel = x => code && x.properties.TOWNCODE === code;
    gTownTop.selectAll("path").classed("selected", sel).classed("muted", x => code && !sel(x));
    gTownBase.selectAll("path").classed("muted", x => code && !sel(x));
    gTownLabel.selectAll("text").interrupt().transition().duration(350)
      .style("opacity", x => !code ? 1 : sel(x) ? 0 : 0.3);
    if (code) { const el = townEl(code); el.parentNode.appendChild(el); }
  }

  // ---------------- 面板 / 麵包屑 ----------------
  const $ = id => document.getElementById(id);

  function renderCrumbs() {
    const c = $("crumbs");
    c.innerHTML = "";
    const add = (text, onClick, cls) => {
      if (c.childNodes.length) { const s = document.createElement("span"); s.className = "sep"; s.textContent = "›"; c.appendChild(s); }
      const el = document.createElement(onClick ? "button" : "span");
      el.textContent = text;
      if (onClick) { el.type = "button"; el.addEventListener("click", onClick); } else el.className = "current";
      if (cls) el.classList.add(cls);
      c.appendChild(el);
    };
    if (state.mode === "country") { add("全台灣"); return; }
    add("全台灣", goCountry);
    if (state.town) {
      add(state.county.properties.COUNTYNAME, leaveTown, "crumb-in");
      add(state.town.properties.TOWNNAME, null, "crumb-in");
    } else add(state.county.properties.COUNTYNAME, null, "crumb-in");
  }

  function setStats(p) {
    $("sPrice").textContent = fmtPrice(p);
    const ch = $("sChange");
    ch.textContent = fmtChange(p);
    ch.classList.toggle("up", !!(p && p.change > 0));
    ch.classList.toggle("down", !!(p && p.change < 0));
  }

  function renderPanel(rebuildList = true) {
    renderCrumbs();
    renderLegend();
    if (!document.getElementById("panel")) return; // 右側面板已移除
    const head = document.querySelector(".panel-head");
    head.classList.remove("swap"); void head.offsetWidth; head.classList.add("swap");

    const anyData = hasCountyPrice || hasTownPrice;
    $("dataNote").hidden = anyData;

    if (state.mode === "country") {
      $("pEyebrow").textContent = "全台灣";
      $("pTitle").textContent = "選擇一個縣市";
      $("pEng").textContent = `${counties.length} 縣市 · ${towns.length} 鄉鎮市區`;
      setStats(null);
      if (rebuildList) buildCountyList();
    } else {
      const c = state.county.properties;
      const n = (townsByCounty.get(c.COUNTYCODE) || []).length;
      if (state.town) {
        const t = state.town.properties;
        $("pEyebrow").textContent = `${c.COUNTYNAME} · ${REGION_OF[c.COUNTYNAME]}`;
        $("pTitle").textContent = t.TOWNNAME;
        $("pEng").textContent = t.TOWNENG;
        setStats(townPrice(state.town));
      } else {
        $("pEyebrow").textContent = `${REGION_OF[c.COUNTYNAME]}${MUNICIPALITY.has(c.COUNTYNAME) ? " · 直轄市" : ""}`;
        $("pTitle").textContent = c.COUNTYNAME;
        $("pEng").textContent = `${c.COUNTYENG} · ${n} 個行政區`;
        setStats(countyPrice(state.county));
      }
      if (state.mode === "town") buildStationList();
      else if (rebuildList) buildTownList();
      document.querySelectorAll("#list .item").forEach(el =>
        el.classList.toggle("selected", !!state.town && el.dataset.code === state.town.properties.TOWNCODE));
    }
    renderLegend();
  }

  function buildCountyList() {
    const list = $("list");
    list.innerHTML = "";
    $("listTitle").textContent = "縣市";
    $("listCount").textContent = counties.length;
    let i = 0;
    for (const r of REGIONS) {
      const g = document.createElement("div"); g.className = "group-title"; g.textContent = r; list.appendChild(g);
      for (const c of counties.filter(c => REGION_OF[c.properties.COUNTYNAME] === r)) {
        list.appendChild(listItem(c.properties.COUNTYCODE, c.properties.COUNTYNAME, countyFill(c), countyPrice(c), i++,
          () => enterCounty(c),
          () => lift(countyEl(c.properties.COUNTYCODE))));
      }
    }
  }

  function buildTownList() {
    const list = $("list");
    list.innerHTML = "";
    const feats = (townsByCounty.get(state.county.properties.COUNTYCODE) || []).slice()
      .sort((a, b) => a.properties.TOWNCODE.localeCompare(b.properties.TOWNCODE));
    $("listTitle").textContent = "行政區";
    $("listCount").textContent = feats.length;
    feats.forEach((t, i) => {
      list.appendChild(listItem(t.properties.TOWNCODE, t.properties.TOWNNAME, townFill.get(t.properties.TOWNCODE), townPrice(t), i,
        () => selectTown(t),
        () => lift(townEl(t.properties.TOWNCODE))));
    });
  }

  function buildStationList() {
    const list = $("list");
    list.innerHTML = "";
    const sts = (stationsByTown.get(state.town.properties.TOWNCODE) || []).slice()
      .sort((a, b) => SYS_ORDER[a.sys] - SYS_ORDER[b.sys] || (a.code || "").localeCompare(b.code || ""));
    $("listTitle").textContent = "區內軌道車站";
    $("listCount").textContent = sts.length;
    if (!sts.length) {
      list.innerHTML = `<p class="empty">這一區沒有高鐵、台鐵或捷運車站。</p>`;
      return;
    }
    let i = 0;
    for (const sys of ["hsr", "tra", "metro"]) {
      const group = sts.filter(s => s.sys === sys);
      if (!group.length) continue;
      const g = document.createElement("div"); g.className = "group-title"; g.textContent = SYS_LABEL[sys]; list.appendChild(g);
      for (const s of group) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "item station-item";
        b.style.animationDelay = `${Math.min(i++, 30) * 18}ms`;
        b.innerHTML = `<span class="swatch round" style="border-color:${s.color}"></span><span class="name">${s.name}${s.sys === "metro" ? "" : "站"}</span><span class="val">${s.sys === "metro" ? s.lineLabel : ""}</span>`;
        const el = () => gStations.select(`[data-id="${s.id}"]`);
        b.addEventListener("mouseenter", () => el().classed("hot", true).raise());
        b.addEventListener("mouseleave", () => el().classed("hot", false));
        list.appendChild(b);
      }
    }
  }

  function listItem(code, name, color, p, i, onClick, onHover) {
    const b = document.createElement("button");
    b.type = "button"; b.className = "item"; b.dataset.code = code;
    b.style.animationDelay = `${Math.min(i, 30) * 18}ms`;
    b.innerHTML = `<span class="swatch" style="background:${color}"></span><span class="name">${name}</span><span class="val">${fmtPrice(p)}</span>`;
    b.addEventListener("click", onClick);
    b.addEventListener("mouseenter", onHover);
    b.addEventListener("mouseleave", unlift);
    return b;
  }

  function syncListHover(code) {
    document.querySelectorAll("#list .item.hover").forEach(el => el.classList.remove("hover"));
    if (!code) return;
    const el = document.querySelector(`#list .item[data-code="${code}"]`);
    if (el) { el.classList.add("hover"); el.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
  }

  const fmtTick = v => (Math.abs(v) >= 10 ? v.toFixed(0) : v.toFixed(1));
  function renderLegend() {
    const lg = $("legend");
    const scale = state.mode === "county" ? (hasTownPrice ? townPriceScale : null) : (hasCountyPrice ? countyPriceScale : null);
    if (!scale) { lg.hidden = true; return; }
    const [a, b] = scale.domain();
    const stops = d3.range(0, 1.01, 0.1).map(t => scale(a + (b - a) * t)).join(",");
    lg.hidden = false;
    lg.innerHTML = `每坪均價（萬元）<div class="bar" style="background:linear-gradient(90deg,${stops})"></div>
      <div class="ticks"><span>${fmtTick(a)}</span><span>${fmtTick((a + b) / 2)}</span><span>${fmtTick(b)}</span></div>`;
  }

  // ---------------- 尺寸改變 ----------------
  function redrawAll() {
    measure();
    townBoundsCache.clear();
    viewport.selectAll("path").attr("d", path);
    gCountyLabel.selectAll("text").each(function (d) {
      const p = projection(labelPoint(d, "c" + d.properties.COUNTYCODE)); d3.select(this).attr("x", p[0]).attr("y", p[1]);
    });
    gTownLabel.selectAll("text").each(function (d) {
      const p = projection(labelPoint(d, "t" + d.properties.TOWNCODE)); d3.select(this).attr("x", p[0]).attr("y", p[1]);
    });
    gTransit.selectAll("path").attr("d", d => lineD(d.c));
    gStations.selectAll("circle").attr("cx", d => projection(d.xy)[0]).attr("cy", d => projection(d.xy)[1]);
    viewport.interrupt("fly");
    applyView(state.mode === "town" ? townView(state.town) : state.mode === "county" ? countyView(state.county) : countryView());
    layoutStationLabels();
    if (state.mode === "town") detail.style.setProperty("--detail-w", detailWidth() + "px");
  }
  let rt;
  window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(redrawAll, 120); });

  // ---------------- 啟動：先載入房價總覽，再畫地圖 ----------------
  (async () => {
    try { setPriceData(await API.overview()); }
    catch (e) { console.warn("[API] 讀取房價總覽失敗，先不上色", e); setPriceData(null); }
    measure();
    drawCounties();
    drawTransit();
    applyView(countryView());
    renderPanel();
    introAnimation();
  })();

  // 給之後串資料用的小工具：在 console 輸入 TW.listCodes('高雄市')
  window.TW = {
    listCodes(countyName) {
      const c = counties.find(c => c.properties.COUNTYNAME === countyName);
      if (!c) return counties.map(c => ({ 縣市: c.properties.COUNTYNAME, COUNTYCODE: c.properties.COUNTYCODE }));
      return (townsByCounty.get(c.properties.COUNTYCODE) || []).map(t => ({ 區: t.properties.TOWNNAME, TOWNCODE: t.properties.TOWNCODE }));
    },
    enterCounty: name => { const c = counties.find(c => c.properties.COUNTYNAME === name); if (c) enterCounty(c); },
    goCountry,
  };
})();
