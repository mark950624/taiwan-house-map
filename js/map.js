/* 台灣房價地圖 — 前端互動
 * 全台縣市 → 點擊平滑縮放 → 該縣市的鄉鎮市區
 * 依賴：d3 v7、topojson-client、data/taiwan-towns.js、data/transit.js、js/api.js
 */
(() => {
  "use strict";

  // ---------------- 資料 ----------------
  const topo = window.TW_TOPO;
  // 房價資料：啟動時由 API.overview() 從後端 /api/overview 載入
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
  const NO_DATA = "#2b3038";   // 沒有均價（成交太少）的區：中性灰，跟色階分得開

  const countyPrice = d => PRICE.counties[d.properties.COUNTYCODE];
  const townPrice = d => PRICE.towns[d.properties.TOWNCODE];

  const countyFill = d => {
    if (hasCountyPrice) { const p = countyPrice(d); return p && p.price != null ? countyPriceScale(p.price) : NO_DATA; }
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
  const gProjects = viewport.append("g").attr("class", "projects");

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
    scaleProjects(k);
  }

  // ---------------- 交通圖層：國道、台鐵、高鐵、捷運 ----------------
  const TRANSIT = window.TW_TRANSIT || { roads: [], lines: [], stations: [] };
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

  // ---------------- 建設標記：每案一個圓章，線型建設把經過的區串起來 ----------------
  const PRJ_TYPE = {
    "捷運": { c: "#5aa9e6", g: "捷" }, "高鐵": { c: "#f47a20", g: "高" }, "鐵路": { c: "#c9d3dc", g: "鐵" },
    "道路": { c: "#47b475", g: "路" }, "產業": { c: "#b48cf2", g: "產" }, "重劃區": { c: "#e9c46a", g: "劃" },
    "都更": { c: "#ff9f5a", g: "更" },
  };
  const LINE_TYPES = new Set(["捷運", "高鐵", "鐵路", "道路"]);
  const LINE_COLORS = [[/黃線|環狀線/, "#f5c518"], [/藍線/, "#3d8fe0"], [/綠線/, "#43b86a"], [/紅線|小港林園/, "#e5484d"],
    [/橘線|岡山路竹/, "#f39c12"], [/萬大/, "#a3d34f"], [/汐東|汐止東湖/, "#9b7fe0"], [/基隆捷運/, "#2bb7c4"]];
  const DONE_RE = /通車|完工|啟用|營運|成圓|進駐|量產|入住|開放申請/;
  let PROJECTS = [];
  const presaleFilter = { months: 12, kind: "all" };   // 新建案篩選：預設只看近 1 年開賣的
  let showProjects = true;
  const townByCode = new Map(towns.map(t => [t.properties.TOWNCODE, t]));

  function setProjects(list) {
    PROJECTS = (list || []).filter(p => !p.done).map(p => {   // 已蓋完（通車／完工）的不畫在地圖上
      let st = PRJ_TYPE[p.type] || { c: "#9aa8b6", g: (p.type || "建").slice(0, 1) };
      const lc = LINE_COLORS.find(([re]) => re.test(p.name));   // 捷運用路線本身的顏色（黃線就畫黃色）
      if (lc && LINE_TYPES.has(p.type)) st = { ...st, c: lc[1] };
      const tf = p.towns.map(c => townByCode.get(c)).filter(Boolean);
      const cf = p.counties.map(c => countyByCode.get(c)).filter(Boolean);
      const countyCodes = new Set([...tf.map(t => t.properties.COUNTYCODE), ...cf.map(c => c.properties.COUNTYCODE)]);
      const coords = (p.coords || []).filter(seg => seg.length);
      return { ...p, st, tf, cf, countyCodes, coords, done: false };
    }).filter(p => p.tf.length || p.cf.length);
    drawProjects();
  }

  // 有實際座標（project_coords.csv）的建設：圓章放在真正的位置，路線畫出實際走向
  // 沒有座標的：全台畫在第一個經過的區；縣市／區畫面在每個經過的區畫一個圓章（放在地名下方）
  function drawProjects() {
    const code = state.county && state.county.properties.COUNTYCODE;
    const curTown = state.mode === "town" && state.town;
    const tPt = t => projection(labelPoint(t, "t" + t.properties.TOWNCODE));
    const cPt = c => projection(labelPoint(c, "c" + c.properties.COUNTYCODE));
    const vis = !showProjects || !code ? [] : PROJECTS.filter(p => p.countyCodes.has(code));   // 全台畫面不畫，點進縣市才顯示
    const marks = [], lines = [];
    const dist2 = (a, b) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2;
    vis.forEach(p => {
      if (p.coords.length) {
        const segs = p.coords.map(seg => seg.map(xy => projection(xy)));
        const all = segs.flat();
        if (all.length > 1) segs.filter(sg => sg.length > 1).forEach((sg, i) => lines.push({ key: p.id + "#" + i, p, pts: sg }));
        // 圓章：單點就在那個點；路線在全台畫面放中間，縣市／區畫面放離目前區（或縣市中心）最近的那一站
        let pt = all[Math.floor((all.length - 1) / 2)];
        if (code && all.length > 1) {
          const ref = curTown ? tPt(curTown) : cPt(countyByCode.get(code));
          pt = all.reduce((b, q) => dist2(q, ref) < dist2(b, ref) ? q : b, all[0]);
        }
        const town = p.tf.find(t => t.properties.COUNTYCODE === code) || p.tf[0] || null;
        marks.push({ key: p.id, p, pt, town, exact: true, here: curTown && p.tf.includes(curTown) });
        return;
      }
      if (!code) {
        const pt = p.tf.length ? tPt(p.tf[0]) : cPt(p.cf[0]);
        marks.push({ key: p.id, p, pt, town: p.tf[0] || null });
        return;
      }
      const tf = p.tf.filter(t => t.properties.COUNTYCODE === code);
      if (tf.length) {
        tf.forEach(t => marks.push({ key: p.id + "|" + t.properties.TOWNCODE, p, pt: tPt(t), town: t,
          here: curTown && t === curTown }));
      } else {
        // 整個縣市的建設：區畫面放在目前這一區旁邊，縣市畫面放在縣市中心
        marks.push({ key: p.id + "|all", p, pt: curTown ? tPt(curTown) : cPt(countyByCode.get(code)), town: null, whole: true });
      }
    });
    // 同一點上的多個圓章排成一圈（偏移量是螢幕像素），放在地名下方
    // 有實際座標的直接蓋在那個點上；沒有座標的放在地名下方
    const base = code ? 22 : 11;
    d3.group(marks, m => (m.exact ? "x" : "") + m.pt.map(v => Math.round(v * 2)).join(",")).forEach(arr => arr.forEach((m, i) => {
      const n = arr.length, r = n === 1 ? 0 : code ? 11 + n * 1.6 : 4 + n, a = -Math.PI / 2 + i * 2 * Math.PI / n;
      m.off = m.exact ? [Math.cos(a) * r, Math.sin(a) * r] : [Math.cos(a) * r, Math.sin(a) * r + base + (n > 1 ? r : 0)];
    }));

    gProjects.selectAll("path.prj-line").data(lines, d => d.key).join("path")
      .attr("class", "prj-line").attr("stroke", d => d.p.st.c)
      .attr("d", d => d3.line()(d.pts));

    const g = gProjects.selectAll("g.prj").data(marks, d => d.key).join(enter => {
      const e = enter.append("g").attr("class", "prj");
      e.append("circle").attr("class", "prj-halo").attr("r", 13);
      e.append("circle").attr("class", "prj-dot").attr("r", 10);
      e.append("text").attr("class", "prj-glyph").attr("dy", "0.05em");
      return e;
    });
    g.classed("done", d => d.p.done).classed("here", d => !!d.here).classed("whole", d => !!d.whole)
      .style("--c", d => d.p.st.c)
      .on("pointerenter", (e, d) => { unlift(); showProjectTip(e, d.p); d3.select(e.currentTarget).raise().classed("hot", true); })
      .on("pointermove", moveTooltip)
      .on("pointerleave", e => { hideTooltip(); d3.select(e.currentTarget).classed("hot", false); })
      .on("click", (e, d) => { e.stopPropagation(); hideTooltip(); goToProject(d.p, d.town); });
    g.select("text").text(d => d.p.st.g);
    stage.classList.toggle("prj-country", !code);
    scaleProjects(state.k);
  }

  function scaleProjects(k) {
    gProjects.selectAll("g.prj").attr("transform", d =>
      `translate(${d.pt[0]},${d.pt[1]}) scale(${1 / k}) translate(${d.off[0]},${d.off[1]})`);
  }

  function showProjectTip(e, d) {
    const ms = d.milestones || [];
    const lastDone = ms.filter(m => m.status !== "預計").slice(-1)[0];
    const next = ms.find(m => m.status === "預計");
    const where = d.tf.length ? d.tf.slice(0, 4).map(t => t.properties.TOWNNAME).join("、") + (d.tf.length > 4 ? "…" : "")
      : d.cf.map(c => c.properties.COUNTYNAME).join("、") + "整體";
    tooltip.innerHTML = `
      <div class="t-name">${esc(d.name)}</div>
      <div class="t-eng"><span class="t-dot" style="background:${d.st.c}"></span>${esc(d.type || "建設")}・${esc(where)}</div>
      ${lastDone ? `<div class="t-row"><span>${esc(lastDone.label)}</span><b>${fmtDate(lastDone.date)}</b></div>` : ""}
      ${next ? `<div class="t-row"><span>${esc(next.label)}（預計）</span><b>${fmtDate(next.date)}</b></div>` : ""}
      <div class="t-tip">${d.tf.length ? "點擊查看所在行政區的建案" : "整個縣市的建設，點這個縣市的任一區都看得到"}</div>`;
    tooltip.classList.add("show"); moveTooltip(e);
  }

  // 點建設：跳到它經過的第一個區（目前縣市優先），並展開「相關建案」
  async function goToProject(d, prefer) {
    const code = state.county && state.county.properties.COUNTYCODE;
    const town = prefer || d.tf.find(t => t.properties.COUNTYCODE === code) || d.tf[0];
    if (!town) {
      if (state.mode === "town") {   // 整個縣市的建設：直接展開目前這一區的「相關建案」
        const acc = detail.querySelectorAll(".acc")[2];
        if (acc && !acc.classList.contains("expanded")) acc.querySelector(".acc-head").click();
        return;
      }
      const c = d.cf.find(c => c.properties.COUNTYCODE === code) || d.cf[0];
      if (c && state.county !== c) await enterCounty(c);
      return;
    }
    const county = countyByCode.get(town.properties.COUNTYCODE);
    if (state.county !== county) await enterCounty(county);
    await selectTown(town);
    const acc = detail.querySelectorAll(".acc")[2];
    if (acc && !acc.classList.contains("expanded")) acc.querySelector(".acc-head").click();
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
      return new Map(feats.map(f => { const p = townPrice(f); return [f.properties.TOWNCODE, p && p.price != null ? townPriceScale(p.price) : NO_DATA]; }));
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

  function showTooltip(e, name, eng, p, tip) {
    tooltip.innerHTML = `
      <div class="t-name">${name}</div>
      <div class="t-eng">${eng}</div>
      <div class="t-row"><span>每坪均價</span><b>${fmtPrice(p)}${p && p.price != null ? " 萬" : ""}</b></div>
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
    showTooltip(e, d.properties.COUNTYNAME, d.properties.COUNTYENG, countyPrice(d),
      state.mode === "country" ? "點擊或滾輪放大查看各區" : "點擊切換到此縣市");
  }
  function onTownEnter(e, d) {
    if (isCurTown(d)) { unlift(); hideTooltip(); return; } // 目前這一區不浮起，避免擋住路線
    lift(townEl(d.properties.TOWNCODE));
    showTooltip(e, d.properties.TOWNNAME, d.properties.TOWNENG, townPrice(d),
      state.mode === "town" ? "點擊切換到此區" : "點擊或滾輪放大進入此區");
  }
  function onLeave() { unlift(); hideTooltip(); }

  // ---------------- 手動縮放與平移 ----------------
  const stageRect = () => stage.getBoundingClientRect();
  function zoomAt(px, py, factor) {
    if (state.mode === "country" || !state.view) return;
    viewport.interrupt("fly");
    const base = baseViewK(), k0 = state.k;
    const kMin = base * 0.8, kMax = base * (state.mode === "town" ? 6 : ZOOM_ENTER_K);
    const k1 = Math.max(kMin, Math.min(kMax, k0 * factor));
    // 已經頂到上下限還繼續滾 → 累積「推力」，給滾輪切換層級用
    if (factor > 1 && k0 * factor > kMax) overflow = Math.max(0, overflow) + Math.log(k0 * factor / Math.max(k0, kMax));
    else if (factor < 1 && k0 * factor < kMin) overflow = Math.min(0, overflow) + Math.log(k0 * factor / Math.min(k0, kMin));
    else overflow = 0;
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

  // ---------------- 滾輪切換層級：放大到底進入游標下的縣市／區，縮小到底回上一層 ----------------
  const ZOOM_ENTER_K = 3.2;          // 縣市畫面放大到原本的幾倍，再往前滾就進入游標下的區
  const PUSH = Math.log(1.35);       // 頂到上下限後還要再滾多少才切換（避免不小心切走）
  let overflow = 0, wheelLockUntil = 0, wheelPush = 0;
  const hitUnder = (x, y) => {
    for (const el of document.elementsFromPoint(x, y)) {
      const d = el.__data__;
      if (el.closest && el.closest("#detail, .trend-modal")) return null;
      if (d && d.properties && (d.properties.TOWNCODE || d.properties.COUNTYCODE) && el.closest("svg")) return d;
    }
    return null;
  };
  async function wheelSwitch(dir, x, y) {
    wheelLockUntil = Date.now() + 900; overflow = 0; wheelPush = 0;
    hideTooltip(); unlift();
    if (dir < 0) { goUp(); return; }
    const d = hitUnder(x, y);
    if (!d) return;
    if (d.properties.TOWNCODE) { if (!isCurTown(d)) await selectTown(d); }
    else if (!state.county || state.county.properties.COUNTYCODE !== d.properties.COUNTYCODE) await enterCounty(d);
  }

  svg.node().addEventListener("wheel", e => {
    e.preventDefault();
    // 剛切換完：持續在滾的都吃掉，要停一下再滾才會繼續縮放（一次滾動只換一層）
    if (Date.now() < wheelLockUntil) { wheelLockUntil = Math.max(wheelLockUntil, Date.now() + 350); return; }
    const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018));
    if (state.mode === "country") {                     // 全台畫面不能手動縮放：往前滾一段就進入縣市
      if (factor > 1) { wheelPush += Math.log(factor); if (wheelPush > PUSH) wheelSwitch(1, e.clientX, e.clientY); }
      else wheelPush = 0;
      return;
    }
    const r = stageRect();
    zoomAt(e.clientX - r.left, e.clientY - r.top, factor);
    if (overflow > PUSH) {
      // 區畫面已放到最大：游標停在別區才切過去，停在本區就不動
      const d = hitUnder(e.clientX, e.clientY);
      if (state.mode === "county" || (d && d.properties.TOWNCODE && !isCurTown(d))) wheelSwitch(1, e.clientX, e.clientY);
      else overflow = 0;
    } else if (overflow < -PUSH) wheelSwitch(-1, e.clientX, e.clientY);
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
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    if (!trendModal.hidden) closeTrendModal(); else goUp();
  });

  function setStageMode() {
    stage.classList.toggle("is-county", state.mode !== "country");
    stage.classList.toggle("is-town", state.mode === "town");
    $("backLabel").textContent = state.mode === "town" ? state.county.properties.COUNTYNAME : "全台";
    $("transitLegend").hidden = state.mode === "country";
    if (state.mode === "town") renderDetail(); else detail.classList.remove("open");
    closeTrendModal();
    drawProjects();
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
      ${(info.history || []).length >= 2 ? `<div class="trend-head"><span>每季走勢</span><button type="button" class="trend-expand" id="trendExpand" title="放大走勢圖"><svg viewBox="0 0 24 24"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/></svg>放大</button></div><div class="trend" id="trendBox"></div>` : ""}
      ${info.count ? `<p class="acc-note">近 12 個月 ${info.count} 筆成交（中位數）</p>` : ""}
      ${info.updated ? `<p class="acc-note">資料：${esc(info.updated)}</p>` : ""}`
      : loading ? LOADING : failed ? FAILED
      : emptyState(`${esc(t.TOWNNAME)}的房價資料尚未串接。<br>後端 <code>/api/towns/${t.TOWNCODE}</code> 回傳 <code>price</code> 後會顯示在這裡。`);

    if ($("trendBox")) {
      drawTrend($("trendBox"), info, t.TOWNNAME, c.COUNTYNAME);
      $("trendExpand").addEventListener("click", e => { e.stopPropagation(); openTrendModal(info, t.TOWNNAME, c.COUNTYNAME); });
      if (trendModalData && trendModalData.townName === t.TOWNNAME) { trendModalData.info = info; drawTrendModal(); }
    }

    // 2. 適用政策（中央＋本縣市；事件也列在這裡）
    const pol = info.policies || [];
    const nLocal = pol.filter(p => p.scope !== "全國").length;
    $("accPolicySummary").textContent = pol.length ? (nLocal ? `${pol.length} 項・地方 ${nLocal}` : `${pol.length} 項`) : loading ? "讀取中…" : "尚無資料";
    $("accPolicy").innerHTML = pol.length
      ? itemList(pol, p => `
        <div class="ev-head"><b>${esc(p.title)}</b>${dirTag(p.direction)}</div>
        <div class="ev-meta">${[fmtDate(p.date), p.kind === "事件" ? "事件" : p.scope === "全國" ? "中央" : esc(c.COUNTYNAME), esc(p.issuer || p.category || "")].filter(Boolean).join("・")}</div>
        ${p.desc ? `<span>${esc(p.desc)}</span>` : ""}${srcLink(p.source)}`)
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會列出適用此區的房市政策，例如信用管制、囤房稅、青年購屋貸款、都更與危老條例等。");

    // 3. 相關建案：公共建設（本區優先）＋ 預售屋新建案（實價登錄）
    const prj = info.projects || [];
    const pre = info.presale || [];
    const nHere = prj.filter(p => p.scope === "本區").length;
    $("accProjectSummary").textContent = prj.length || pre.length
      ? [prj.length ? `建設 ${prj.length}` : "", pre.length ? `新建案 ${pre.length}` : ""].filter(Boolean).join("・")
      : loading ? "讀取中…" : "尚無資料";
    const prjHtml = prj.length ? itemList(prj, p => `
        <div class="ev-head"><b>${esc(p.name)}</b>${dirTag(p.direction)}</div>
        <div class="ev-meta">${[esc(p.type || ""), p.scope === "本區" ? `經過${esc(t.TOWNNAME)}` : `${esc(c.COUNTYNAME)}整體`].filter(Boolean).join("・")}</div>
        ${p.desc ? `<span>${esc(p.desc)}</span>` : ""}
        ${p.milestones && p.milestones.length ? `<ol class="ms">${p.milestones.map(m => `
          <li class="${m.status === "預計" ? "plan" : "done"}${START_RE.test(m.label) ? " start" : ""}"><i></i><em>${fmtDate(m.date) || "—"}</em>${esc(m.label)}</li>`).join("")}</ol>` : ""}
        ${srcLink(p.source)}`, nHere > 6 ? nHere : 6) : `<p class="acc-empty">這一區目前沒有整理到公共建設。</p>`;
    const shortType = s => (s || "").replace(/\(.*\)/, "");
    const preItem = p => `
        <div class="ev-head"><b>${esc(p.name)}</b>${p.price ? `<em class="ev-price">${p.price}<small> 萬/坪</small></em>` : ""}</div>
        <div class="ev-meta">${[esc(p.road || ""), esc(shortType(p.type)), p.floors ? `${p.floors} 樓` : ""].filter(Boolean).join("・")}</div>
        <span>${p.before_window ? `${fmtDate(p.first.slice(0, 7))} 前已開賣` : `${fmtDate(p.first.slice(0, 7))} 開賣`}・已成交 ${p.units} 戶${p.last ? `・最近一筆 ${fmtDate(p.last.slice(0, 7))}` : ""}</span>`;
    const chips = (key, opts) => `<div class="pre-chips" data-key="${key}">${opts.map(([v, l]) =>
      `<button type="button" class="pre-chip${String(presaleFilter[key]) === String(v) ? " on" : ""}" data-v="${v}">${l}</button>`).join("")}</div>`;
    const filterHtml = pre.length ? `<div class="pre-filter">
        ${chips("months", [[6, "近半年"], [12, "近 1 年"], [24, "近 2 年"], [0, "全部"]])}
        ${chips("kind", [["all", "全部類型"], ["大樓", "大樓"], ["華廈", "華廈"], ["透天", "透天"]])}
      </div><div id="preList"></div>` : `<p class="acc-empty">實價登錄裡這一區近五年沒有預售屋建案。</p>`;
    $("accProject").innerHTML = prj.length || pre.length ? `
      <h4 class="acc-sub">公共建設<small>捷運、園區、重劃區…</small></h4>${prjHtml}
      <h4 class="acc-sub">新建案<small>實價登錄預售屋・依開賣時間新到舊</small></h4>${filterHtml}`
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會列出此區的重大建設與新建案，例如捷運新線、重劃區、科學園區，以及預售屋建案。");
    const renderPresale = () => {
      const box = $("preList"); if (!box) return;
      const { months, kind } = presaleFilter;
      const cut = months ? new Date(Date.now() - months * 30.44 * 864e5).toISOString().slice(0, 7) : "";
      const list = pre.filter(p => (!months || (!p.before_window && (p.first || "").slice(0, 7) >= cut))
        && (kind === "all" || (p.type || "").includes(kind)));
      box.innerHTML = list.length ? itemList(list, preItem, 5)
        : `<p class="acc-empty">這個條件下沒有新建案${months ? "，可以把時間放寬看看" : ""}。</p>`;
      $("accProjectSummary").textContent = [prj.length ? `建設 ${prj.length}` : "", pre.length ? `新建案 ${list.length}` : ""].filter(Boolean).join("・") || "尚無資料";
    };
    $("accProject").querySelectorAll(".pre-chips").forEach(g => g.addEventListener("click", e => {
      const b = e.target.closest(".pre-chip"); if (!b) return;
      e.stopPropagation();
      presaleFilter[g.dataset.key] = g.dataset.key === "months" ? +b.dataset.v : b.dataset.v;
      g.querySelectorAll(".pre-chip").forEach(x => x.classList.toggle("on", x === b));
      renderPresale();
    }));
    renderPresale();

    // 4. 走勢預測
    const fc = info.forecast;
    $("accForecastSummary").textContent = fc && fc.label ? fc.label : loading ? "讀取中…" : "尚無資料";
    $("accForecast").innerHTML = fc
      ? `${fc.text ? `<p class="acc-text">${esc(fc.text)}</p>` : ""}${fc.history ? sparkline(fc.history, fc.predict || []) : ""}`
      : loading ? LOADING : failed ? FAILED
      : emptyState("這裡會顯示依歷史價格、建設與政策推估的未來房價走勢。");

  }

  // 政策／建設清單共用：超過 limit 筆時先收起來，按「顯示全部」展開
  function itemList(items, row, limit = 6) {
    const li = (x, hidden) => `<li class="ev${hidden ? " ev-more" : ""}">${row(x)}</li>`;
    const more = items.length - limit;
    return `<ul class="acc-list${more > 0 ? " collapsed" : ""}">${items.map((x, i) => li(x, i >= limit)).join("")}</ul>`
      + (more > 0 ? `<button type="button" class="ev-toggle" onclick="this.previousElementSibling.classList.toggle('collapsed');this.textContent=this.previousElementSibling.classList.contains('collapsed')?'顯示全部（還有 ${more} 項）':'收起'">顯示全部（還有 ${more} 項）</button>` : "");
  }
  const DIR_CLASS = { "抑制": "down", "利空": "down", "支撐": "up", "利多": "up" };
  const dirTag = d => d ? `<em class="ev-dir ${DIR_CLASS[d] || ""}">${esc(d)}</em>` : "";
  const fmtDate = d => d ? esc(String(d).replace(/-/g, "/")) : "";
  const srcLink = u => u && /^https?:\/\//.test(u) ? `<a class="ev-src" href="${esc(u)}" target="_blank" rel="noopener noreferrer">來源 ↗</a>` : "";

  // ---------------- 當前價格：每季走勢＋政策／建設節點 ----------------
  // 季 "2024Q1" → 該季中間的日期；事件日期 "2024"、"2024-03"、"2024-03-15" → Date
  const qDate = q => { const [y, n] = q.split("Q").map(Number); return new Date(y, (n - 1) * 3 + 1, 15); };
  const qStart = q => { const [y, n] = q.split("Q").map(Number); return new Date(y, (n - 1) * 3, 1); };
  const qEnd = q => { const [y, n] = q.split("Q").map(Number); return new Date(y, n * 3, 0); };
  function evDate(s) {
    const m = /^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?/.exec(s || "");
    if (!m) return null;
    return new Date(+m[1], m[2] ? +m[2] - 1 : 6, m[3] ? +m[3] : m[2] ? 15 : 1);
  }
  const DIR_COLOR = { up: "#ff8a7a", down: "#6fd3a8", "": "#9aa8b6" };

  // opt.big = 放大版（地圖上方的大面板）：字、節點、列距都放大
  // 圖下方三列：政策（節點）、建設（施工期間長條＋里程碑）、新案（每季開賣的預售屋建案數）
  const START_RE = /動工|開工|動土|施工|整地|復工/;
  const END_RE = /通車|完工|啟用|營運|成圓|量產/;
  function drawTrend(box, info, townName, countyName, opt = {}) {
    const big = !!opt.big;
    const hist = info.history || [], chist = info.county_history || [];
    box.innerHTML = "";
    const W0 = Math.max(280, Math.floor(box.clientWidth - (big ? 0 : 12)));
    const F = big ? 13 : 11;
    const m = { l: big ? 52 : 38, r: big ? 18 : 10, t: big ? 16 : 12 };
    const x0 = qStart(hist[0][0]), x1 = qEnd(hist[hist.length - 1][0]);
    const x = d3.scaleTime().domain([x0, x1]).range([m.l, W0 - m.r]);
    const clampX = d => x(d < x0 ? x0 : d > x1 ? x1 : d);
    const S = big ? 6 : 4.6, stackGap = big ? 8.5 : 6.5, maxStack = big ? 3 : 2;

    // ---- 政策節點 ----
    const evs = [];
    (info.policies || []).forEach(p => {
      const d = evDate(p.date);
      if (d && d >= x0 && d <= x1) evs.push({ lane: 0, d, dir: DIR_CLASS[p.direction] || "", local: p.scope !== "全國",
        title: p.title, sub: `${fmtDate(p.date)}・${p.kind === "事件" ? "事件" : p.scope === "全國" ? "中央" : esc(countyName)}${p.direction ? "・" + esc(p.direction) : ""}` });
    });

    // ---- 建設：每案一列，畫「動工 → 通車／完工」的施工期間，再把里程碑點在上面 ----
    const bars = [];
    (info.projects || []).forEach(p => {
      const ms = (p.milestones || []).map(mm => ({ ...mm, d: evDate(mm.date) })).filter(mm => mm.d).sort((a, b) => a.d - b.d);
      if (!ms.length) return;
      const st = ms.find(mm => START_RE.test(mm.label) && mm.status !== "預計");
      const done = ms.find(mm => END_RE.test(mm.label) && mm.status !== "預計");
      const plan = ms.find(mm => END_RE.test(mm.label) && mm.status === "預計");
      const s = st ? st.d : null;
      const e = done ? done.d : null;
      const inRange = ms.some(mm => mm.d >= x0 && mm.d <= x1) || (s && s < x1 && (!e || e > x0));
      if (!inRange) return;
      bars.push({ p, s, e, plan, sDate: st && st.date, eDate: done && done.date, ms: ms.filter(mm => mm.d >= x0 && mm.d <= x1), dir: DIR_CLASS[p.direction] || "",
        local: p.scope === "本區", sortKey: s || (ms[0] && ms[0].d) });
    });
    bars.sort((a, b) => (b.local - a.local) || (a.sortKey - b.sortKey));
    const maxBars = big ? 8 : 5;
    const shownBars = bars.slice(0, maxBars);

    // ---- 新案：預售屋第一筆簽約落在哪一季 ----
    const qKey = d => `${d.getFullYear()}Q${Math.floor(d.getMonth() / 3) + 1}`;
    const launches = d3.rollup((info.presale || []).filter(p => !p.before_window && p.first)
      .map(p => ({ ...p, d: evDate(p.first) })).filter(p => p.d >= x0 && p.d <= x1), v => v, p => qKey(p.d));
    const qs = hist.map(h => h[0]);
    const launchQ = qs.map(q => ({ q, list: (launches.get(q) || []).sort((a, b) => b.units - a.units) }));
    const maxLaunch = d3.max(launchQ, l => l.list.length) || 0;

    // ---- 版面 ----
    const plotH = big ? Math.max(170, (opt.height || 420) - 150 - (shownBars.length * 24) - 50) : 150;
    const plotB = m.t + plotH, axisY = plotB + F + 6;
    const laneTitle = big ? 30 : 26;
    const polY = axisY + (big ? 40 : 30);
    const barRow = big ? 24 : 10;
    const prjTop = polY + laneTitle - 8 + (big ? 10 : 0), prjY = i => prjTop + i * barRow;
    const prjBottom = prjTop + Math.max(1, shownBars.length) * barRow;
    const newTop = prjBottom + (big ? 14 : 10), newH = big ? 40 : 28, newBase = newTop + newH;
    const H0 = newBase + (big ? 8 : 6);

    const y = (() => {
      const cPts0 = chist.filter(p => qDate(p[0]) >= x0 && qDate(p[0]) <= x1);
      const vals = hist.map(p => p[1]).concat(cPts0.map(p => p[1]));
      return d3.scaleLinear().domain(d3.extent(vals)).nice(big ? 6 : 4).range([plotB, m.t]);
    })();
    const cPts = chist.filter(p => qDate(p[0]) >= x0 && qDate(p[0]) <= x1);
    const line = d3.line().x(p => x(qDate(p[0]))).y(p => y(p[1])).curve(d3.curveMonotoneX);

    evs.sort((a, b) => a.d - b.d);
    const lastX = [];
    evs.forEach(e => {
      e.x = x(e.d);
      let k = 0; while (k < maxStack && lastX[k] != null && e.x - lastX[k] < S * 1.6) k++;
      lastX[k] = e.x; e.y = polY - k * stackGap;
    });

    const svgT = d3.create("svg").attr("class", `trend-svg${big ? " big" : ""}`)
      .attr("width", W0).attr("height", H0).attr("viewBox", `0 0 ${W0} ${H0}`).style("--f", F + "px");
    const years = d3.timeYear.range(d3.timeYear.ceil(x0), x1);
    const yearBands = [x0, ...years].map((d, i, a) => [d, a[i + 1] || x1]);
    svgT.append("g").selectAll("rect").data(yearBands.filter((_, i) => i % 2 === 1)).join("rect").attr("class", "tr-band")
      .attr("x", d => x(d[0])).attr("width", d => x(d[1]) - x(d[0])).attr("y", m.t).attr("height", H0 - m.t);
    const yt = y.ticks(big ? 6 : 4);
    svgT.append("g").selectAll("line").data(yt).join("line").attr("class", "tr-grid")
      .attr("x1", m.l).attr("x2", W0 - m.r).attr("y1", d => y(d)).attr("y2", d => y(d));
    svgT.append("g").selectAll("text").data(yt).join("text").attr("class", "tr-ytick")
      .attr("x", m.l - 8).attr("y", d => y(d)).text(d => d);
    svgT.append("g").selectAll("text").data(yearBands).join("text").attr("class", "tr-xtick")
      .attr("x", d => (x(d[0]) + x(d[1])) / 2).attr("y", axisY).text(d => d[0].getFullYear())
      .style("display", d => x(d[1]) - x(d[0]) < F * 2.6 ? "none" : null);
    // 列標題與分隔線
    [["政策", polY], ["建設", prjTop + (prjBottom - prjTop) / 2 - barRow / 2 + 1], ["新案", newTop + newH / 2]]
      .forEach(([t, ly]) => svgT.append("text").attr("class", "tr-lane").attr("x", 2).attr("y", ly).text(t));
    svgT.append("line").attr("class", "tr-lane-line").attr("x1", m.l).attr("x2", W0 - m.r).attr("y1", polY).attr("y2", polY);
    [prjTop - barRow / 2 - 2, newTop - 3].forEach(ly => svgT.append("line").attr("class", "tr-lane-sep")
      .attr("x1", 0).attr("x2", W0 - m.r).attr("y1", ly).attr("y2", ly));
    svgT.append("line").attr("class", "tr-lane-line").attr("x1", m.l).attr("x2", W0 - m.r).attr("y1", newBase).attr("y2", newBase);

    const guide = svgT.append("line").attr("class", "tr-guide").attr("y1", m.t).attr("y2", H0 - 2).style("opacity", 0);

    // 價格線與每季的點
    if (cPts.length >= 2) svgT.append("path").attr("class", "tr-county").attr("d", line(cPts));
    svgT.append("path").attr("class", "tr-town").attr("d", line(hist));
    if (cPts.length >= 2) svgT.append("g").selectAll("circle").data(cPts).join("circle").attr("class", "tr-cpt")
      .attr("cx", p => x(qDate(p[0]))).attr("cy", p => y(p[1])).attr("r", big ? 3 : 2.3);
    svgT.append("g").selectAll("circle").data(hist).join("circle").attr("class", "tr-pt")
      .attr("cx", p => x(qDate(p[0]))).attr("cy", p => y(p[1])).attr("r", big ? 4 : 3);
    const dot = svgT.append("circle").attr("class", "tr-dot").attr("r", big ? 5 : 4).style("opacity", 0);

    // 政策節點
    const evG = svgT.append("g").selectAll("path").data(evs).join("path")
      .attr("class", d => `tr-ev${d.local ? " local" : ""}`)
      .attr("d", `M0,${-S}L${S},0L0,${S}L${-S},0Z`)
      .attr("transform", d => `translate(${d.x},${d.y})`)
      .attr("stroke", d => DIR_COLOR[d.dir]).attr("fill", d => d.local ? DIR_COLOR[d.dir] : "#0e151d");

    // 建設：施工期間長條（還沒完工的延伸到最右邊、用斜線表示施工中）
    const defs = svgT.append("defs");
    ["up", "down", ""].forEach(k => {
      const pat = defs.append("pattern").attr("id", `hatch-${k || "n"}-${big ? "b" : "s"}`).attr("width", 6).attr("height", 6)
        .attr("patternUnits", "userSpaceOnUse").attr("patternTransform", "rotate(45)");
      pat.append("rect").attr("width", 6).attr("height", 6).attr("fill", DIR_COLOR[k]).attr("opacity", .22);
      pat.append("line").attr("x1", 0).attr("y1", 0).attr("x2", 0).attr("y2", 6).attr("stroke", DIR_COLOR[k]).attr("stroke-width", 3).attr("opacity", .75);
    });
    const barG = svgT.append("g").selectAll("g").data(shownBars).join("g").attr("class", "tr-bar")
      .attr("transform", (d, i) => `translate(0,${prjY(i)})`);
    barG.each(function (d) {
      const g = d3.select(this), bh = big ? 7 : 5.5;
      d.y = 0;
      if (d.s && d.s < x1 && (!d.e || d.e > x0)) {
        const xa = clampX(d.s), xb = d.e ? clampX(d.e) : x(x1);
        g.append("rect").attr("class", `tr-bar-rect${d.e ? "" : " ongoing"}`).attr("x", xa).attr("y", -bh / 2)
          .attr("width", Math.max(2, xb - xa)).attr("height", bh).attr("rx", bh / 2)
          .attr("fill", d.e ? DIR_COLOR[d.dir] : `url(#hatch-${d.dir || "n"}-${big ? "b" : "s"})`)
          .attr("opacity", d.e ? .55 : 1);
        if (d.s < x0) g.append("path").attr("class", "tr-bar-arrow").attr("d", `M${x(x0) + 1},0l5,-${bh / 2 + 1}v${bh + 2}z`).attr("fill", DIR_COLOR[d.dir]);
      }
      g.selectAll("path.tr-ms").data(d.ms).join("path").attr("class", "tr-ms")
        .attr("d", mm => START_RE.test(mm.label) ? `M0,${-S}L${S * .9},${S * .6}H${-S * .9}Z`
          : `M${-S * .75},${-S * .75}H${S * .75}V${S * .75}H${-S * .75}Z`)
        .attr("transform", mm => `translate(${x(mm.d)},0)`)
        .attr("stroke", DIR_COLOR[d.dir]).attr("fill", mm => mm.status === "預計" ? "#0e151d" : DIR_COLOR[d.dir]);
      if (big) {      // 放大版：在長條左上方寫建設名稱
        const lx = Math.max(m.l, d.s ? clampX(d.s) : (d.ms[0] ? x(d.ms[0].d) : m.l)) + 2;
        g.append("text").attr("class", "tr-bar-label").attr("x", Math.min(lx, W0 - m.r - 160)).attr("y", -bh / 2 - 6)
          .text(d.p.name.length > 22 ? d.p.name.slice(0, 21) + "…" : d.p.name);
      }
    });

    // 新案：每季開賣的建案數（長條）
    const bw = Math.max(3, (x(qEnd(qs[0])) - x(qStart(qs[0]))) * 0.55);
    const ny = d3.scaleLinear().domain([0, Math.max(1, maxLaunch)]).range([newBase, newTop]);
    const newG = svgT.append("g").selectAll("rect").data(launchQ.filter(l => l.list.length)).join("rect").attr("class", "tr-new")
      .attr("x", l => x(qDate(l.q)) - bw / 2).attr("width", bw)
      .attr("y", l => ny(l.list.length)).attr("height", l => newBase - ny(l.list.length)).attr("rx", 1.5);
    if (maxLaunch && big) svgT.append("text").attr("class", "tr-new-max").attr("x", W0 - m.r).attr("y", newTop - 1).text(`最多 ${maxLaunch} 案/季`);

    box.appendChild(svgT.node());
    const tip = document.createElement("div");
    tip.className = "trend-tip";
    box.appendChild(tip);
    const legend = document.createElement("div");
    legend.className = "trend-legend";
    legend.innerHTML = `<span><i class="lg-town"></i>${esc(townName)}</span>${cPts.length >= 2 ? `<span><i class="lg-county"></i>${esc(countyName)}</span>` : ""}
      <span><i class="lg-pol"></i>政策</span><span><i class="lg-bar"></i>施工期間</span><span><i class="lg-hatch"></i>施工中</span>
      <span><i class="lg-start"></i>動工</span><span><i class="lg-new"></i>新案開賣數</span>
      <span><i class="lg-up"></i>利多／支撐</span><span><i class="lg-down"></i>抑制</span>
      ${bars.length > shownBars.length ? `<span class="muted">建設另有 ${bars.length - shownBars.length} 案未畫出</span>` : ""}<em>萬元/坪・每季中位數</em>`;
    box.appendChild(legend);

    const svgEl = svgT.node();
    const showTip = (html, px, py) => {
      tip.innerHTML = html;
      tip.classList.add("show");
      const sr = svgEl.getBoundingClientRect(), br = box.getBoundingClientRect(), tw = tip.offsetWidth, th = tip.offsetHeight;
      tip.style.left = Math.max(0, Math.min(br.width - tw, sr.left - br.left + px - tw / 2)) + "px";
      tip.style.top = big ? Math.max(4, sr.top - br.top + py - th - 16) + "px" : "";
    };
    const clearHot = () => { evG.classed("hot", false); barG.classed("hot", false); newG.classed("hot", false); };
    const hide = () => { tip.classList.remove("show"); guide.style("opacity", 0); dot.style("opacity", 0); clearHot(); };
    const fmtMs = mm => `${fmtDate(mm.date)} ${esc(mm.label)}${mm.status === "預計" ? "（預計）" : ""}`;

    svgT.on("pointermove", e => {
      const sr = svgEl.getBoundingClientRect();
      const px = e.clientX - sr.left, py = e.clientY - sr.top;
      clearHot();
      if (py > plotB + F + 2 && py < prjTop - barRow / 2 - 2) {           // 政策列
        const near = evs.filter(v => Math.abs(v.x - px) < S + 3);
        if (near.length) {
          evG.classed("hot", d => near.includes(d));
          guide.attr("x1", near[0].x).attr("x2", near[0].x).style("opacity", 1); dot.style("opacity", 0);
          showTip(near.slice(0, 4).map(v => `<b>${esc(v.title)}</b><span>${v.sub}</span>`).join("")
            + (near.length > 4 ? `<span>…還有 ${near.length - 4} 項</span>` : ""), near[0].x, polY - 10);
          return;
        }
      } else if (py >= prjTop - barRow / 2 - 2 && py < newTop - 3 && shownBars.length) {   // 建設列
        const i = Math.max(0, Math.min(shownBars.length - 1, Math.round((py - prjTop) / barRow)));
        const b = shownBars[i];
        barG.classed("hot", d => d === b);
        guide.attr("x1", px).attr("x2", px).style("opacity", 1); dot.style("opacity", 0);
        const allMs = (b.p.milestones || []).map(fmtMs);
        showTip(`<b>${esc(b.p.name)}</b><span>${esc(b.p.type || "建設")}・${b.local ? "經過" + esc(townName) : esc(countyName) + "整體"}</span>
          ${b.s ? `<span>施工期間：${fmtDate(b.sDate)} 起${b.e ? "，" + fmtDate(b.eDate) + " 完成" : "，施工中"}</span>` : ""}
          ${allMs.slice(0, 5).map(t => `<span>・${t}</span>`).join("")}`, px, prjY(i) - 8);
        return;
      } else if (py >= newTop - 3) {                                       // 新案列
        const q = launchQ[d3.minIndex(launchQ, l => Math.abs(x(qDate(l.q)) - px))];
        if (q && q.list.length) {
          newG.classed("hot", l => l === q);
          const gx = x(qDate(q.q));
          guide.attr("x1", gx).attr("x2", gx).style("opacity", 1); dot.style("opacity", 0);
          const units = d3.sum(q.list, p => p.units);
          showTip(`<b>${q.q.replace("Q", " 第")}季 新開賣 ${q.list.length} 案（已售 ${units} 戶）</b>`
            + q.list.slice(0, 5).map(p => `<span>${esc(p.name)}・${p.units} 戶${p.price ? `・<em>${p.price}</em> 萬/坪` : ""}</span>`).join("")
            + (q.list.length > 5 ? `<span>…還有 ${q.list.length - 5} 案</span>` : ""), gx, newTop - 6);
          return;
        }
      }
      if (py > plotB + F) { tip.classList.remove("show"); guide.style("opacity", 0); dot.style("opacity", 0); return; }
      const d = x.invert(px);
      const i = d3.minIndex(hist, p => Math.abs(qDate(p[0]) - d));
      const p = hist[i], cp = cPts.find(c => c[0] === p[0]);
      const gx = x(qDate(p[0]));
      guide.attr("x1", gx).attr("x2", gx).style("opacity", 1);
      dot.attr("cx", gx).attr("cy", y(p[1])).style("opacity", 1);
      const prev = hist[i - 4];
      const yoy = prev ? (p[1] / prev[1] - 1) * 100 : null;
      const nq = (launches.get(p[0]) || []).length;
      showTip(`<b>${p[0].replace("Q", " 第")}季</b>
        <span>${esc(townName)} <em>${p[1].toFixed(1)}</em> 萬/坪（${p[2]} 筆）</span>
        ${yoy != null ? `<span>年增 <em class="${yoy > 0 ? "up" : "down"}">${yoy > 0 ? "+" : ""}${yoy.toFixed(1)}%</em></span>` : ""}
        ${cp ? `<span>${esc(countyName)} <em>${cp[1].toFixed(1)}</em> 萬/坪</span>` : ""}
        ${nq ? `<span>本季新開賣 ${nq} 個建案</span>` : ""}`, gx, y(p[1]));
    }).on("pointerleave", hide);
  }

  // ---------------- 放大的走勢圖面板 ----------------
  const trendModal = document.getElementById("trendModal");
  let trendModalData = null;
  function openTrendModal(info, townName, countyName) {
    trendModalData = { info, townName, countyName };
    $("trendModalTitle").textContent = `${countyName} ${townName}・房價走勢與政策、建設`;
    trendModal.hidden = false;
    trendModal.style.setProperty("--detail-w", detailWidth() + "px");
    requestAnimationFrame(() => { trendModal.classList.add("open"); drawTrendModal(); });
  }
  function drawTrendModal() {
    if (!trendModalData || trendModal.hidden) return;
    const box = $("trendBig");
    const d = trendModalData;
    drawTrend(box, d.info, d.townName, d.countyName, { big: true, height: box.clientHeight - 40 });
  }
  function closeTrendModal() {
    if (trendModal.hidden) return;
    trendModal.classList.remove("open");
    trendModal.hidden = true;
    trendModalData = null;
  }
  document.getElementById("trendModalClose").addEventListener("click", e => { e.stopPropagation(); closeTrendModal(); });
  ["click", "pointerdown", "wheel"].forEach(t => trendModal.addEventListener(t, e => e.stopPropagation()));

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

  // ---------------- 麵包屑 ----------------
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

  // 切換層級時更新麵包屑與圖例
  function renderPanel() {
    renderCrumbs();
    renderLegend();
  }

  let tickDigits = 0;
  const fmtTick = v => v.toFixed(tickDigits);
  function renderLegend() {
    const lg = $("legend");
    const scale = state.mode === "county" ? (hasTownPrice ? townPriceScale : null) : (hasCountyPrice ? countyPriceScale : null);
    if (!scale) { lg.hidden = true; return; }
    const [a, b] = scale.domain();
    tickDigits = b - a >= 10 ? 0 : 1;   // 範圍小時多顯示一位小數，刻度才分得開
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
    drawProjects();
    viewport.interrupt("fly");
    applyView(state.mode === "town" ? townView(state.town) : state.mode === "county" ? countyView(state.county) : countryView());
    layoutStationLabels();
    if (state.mode === "town") {
      detail.style.setProperty("--detail-w", detailWidth() + "px");
      trendModal.style.setProperty("--detail-w", detailWidth() + "px");
      if ($("trendBox") && state.town) fillDetail(townDetailCache.get(state.town.properties.TOWNCODE) || null, false);
      drawTrendModal();
    }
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
    API.projects().then(setProjects).catch(e => console.warn("[API] 讀取建設失敗", e));
  })();

  document.getElementById("prjToggle").addEventListener("click", e => {
    e.stopPropagation();
    showProjects = !showProjects;
    e.currentTarget.classList.toggle("on", showProjects);
    e.currentTarget.setAttribute("aria-pressed", showProjects);
    drawProjects();
  });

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
