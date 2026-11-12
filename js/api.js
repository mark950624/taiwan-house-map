/* 前端 API 層：所有跟後端的溝通都集中在這裡
 *
 * 有後端時呼叫：
 *   GET {apiBase}/api/overview          → 各縣市、各區的每坪均價（地圖上色用）
 *   GET {apiBase}/api/towns/{TOWNCODE}  → 單一區的完整資料（右側四個框用）
 * 沒有後端時（直接雙擊 index.html，或後端連不上）會自動改讀 data/price-data.js。
 * 回傳格式見 docs/API.md。
 */
window.API = (() => {
  const cfg = window.APP_CONFIG || {};
  const base = String(cfg.apiBase || "").replace(/\/$/, "");
  const canFetch = location.protocol !== "file:" && cfg.useApi !== false;
  const local = window.PRICE_DATA || { counties: {}, towns: {} };
  let mode = canFetch ? "api" : "local";

  // 免費主機休眠時，第一個請求要等伺服器喚醒（約 1 分鐘），所以最多等 75 秒；
  // 超過 slowAfter 毫秒還沒回應就呼叫 onSlow，讓畫面顯示「喚醒中」
  async function getJSON(path, { timeout = 75000, slowAfter = 4000, onSlow } = {}) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    const slowTimer = onSlow ? setTimeout(onSlow, slowAfter) : null;
    try {
      const res = await fetch(base + path, { headers: { Accept: "application/json" }, signal: ctrl.signal });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(`HTTP ${res.status} ${path}`);
      return await res.json();
    } finally {
      clearTimeout(timer);
      clearTimeout(slowTimer);
    }
  }

  // 本地資料只取地圖上色需要的欄位，跟 /api/overview 的格式一致
  const localOverview = () => ({
    counties: local.counties || {},
    towns: Object.fromEntries(Object.entries(local.towns || {})
      .map(([k, v]) => [k, { price: v.price, change: v.change }])),
  });

  return {
    get mode() { return mode; },

    async overview() {
      if (mode === "api") {
        try {
          const d = await getJSON("/api/overview");
          if (d) return d;
          throw new Error("沒有 /api/overview");
        } catch (e) {
          console.info("[API] 連不到後端，改用本地 data/price-data.js：", e.message);
          mode = "local";
        }
      }
      return localOverview();
    },

    async townDetail(townCode, { onSlow } = {}) {
      if (mode === "api") return getJSON(`/api/towns/${encodeURIComponent(townCode)}`, { onSlow });
      return (local.towns || {})[townCode] || null;
    },
  };
})();
