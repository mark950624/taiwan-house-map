// 房價資料接口（之後由後端 / 爬蟲 / 實價登錄整理後產生）
// 有資料時地圖會自動改成依「每坪均價」上色，並顯示色階圖例。
//
// key：縣市用 COUNTYCODE、鄉鎮市區用 TOWNCODE（內政部代碼，地圖資料內建）
//   例：高雄市 = "64000"、高雄市苓雅區 = "64000080"
//   （代碼可在瀏覽器 console 輸入 TW.listCodes('高雄市') 查詢）
//
// 欄位：
//   price  每坪均價（萬元）
//   change 近一年漲跌幅（%），可省略
//
// 區層級右側四個框（當前價格 / 適用政策 / 相關建案 / 走勢預測）也讀這份資料，
// 在 towns 的每一區加上這些欄位即可（都可省略，沒填就顯示「尚無資料」）：
//   updated   資料時間，例如 "2026 Q3"
//   policies  [{ title: "新青安貸款", desc: "說明…" }, ...]
//   projects  [{ name: "捷運XX線XX站", desc: "預計 2028 通車" }, ...]
//   forecast  { label: "看漲 +3%", text: "說明文字",
//               history: [每期每坪價…], predict: [預測值…] }   ← 會畫成小走勢圖（預測為虛線）
//
// 範例（請換成真實資料）：
// window.PRICE_DATA = {
//   counties: { "64000": { price: 28.5, change: 6.2 } },
//   towns:    { "64000080": { price: 31.2, change: 4.8 } }
// };

window.PRICE_DATA = { counties: {}, towns: {} };
