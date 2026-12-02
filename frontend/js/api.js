/* 前端 API 層：所有跟後端的溝通都集中在這裡（格式見 docs/API.md）
 *   GET {API_BASE}/api/overview          各縣市、各區的每坪均價（地圖上色用）
 *   GET {API_BASE}/api/towns/{TOWNCODE}  單一區的完整資料（右側四個框用，含每季價格歷史）
 *   GET {API_BASE}/api/projects          所有建設（地圖上的建設標記用）
 * 網站要透過伺服器開啟（run.py → 1. 啟動網站），直接雙擊 index.html 會讀不到資料。
 */
window.API = (() => {
  // 後端網址：前後端在同一台伺服器就留空；分開部署時填後端網址，例如 "https://api.example.com"
  const API_BASE = "";

  // 免費主機休眠時，第一個請求要等伺服器喚醒（約 1 分鐘），所以最多等 75 秒；
  // 超過 slowAfter 毫秒還沒回應就呼叫 onSlow，讓畫面顯示「喚醒中」
  async function getJSON(path, { timeout = 75000, slowAfter = 4000, onSlow } = {}) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    const slowTimer = onSlow ? setTimeout(onSlow, slowAfter) : null;
    try {
      const res = await fetch(API_BASE + path, { cache: "no-store", headers: { Accept: "application/json" }, signal: ctrl.signal });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(`HTTP ${res.status} ${path}`);
      return await res.json();
    } finally {
      clearTimeout(timer);
      clearTimeout(slowTimer);
    }
  }

  return {
    version: () => getJSON("/api/data-version"),
    overview: () => getJSON("/api/overview"),
    townDetail: (townCode, { onSlow } = {}) => getJSON(`/api/towns/${encodeURIComponent(townCode)}`, { onSlow }),
    projects: () => getJSON("/api/projects"),
  };
})();
