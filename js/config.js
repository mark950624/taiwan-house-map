// 前端設定
// apiBase：後端網址
//   ""                         → 跟網頁同一個網址（用 FastAPI 一起提供網頁時就這樣設）
//   "https://api.example.com"  → 前後端分開部署時，填後端網址（後端要開 CORS）
// useApi：false 時完全不呼叫後端，只讀 data/price-data.js
window.APP_CONFIG = {
  apiBase: "",
  useApi: true,
};
