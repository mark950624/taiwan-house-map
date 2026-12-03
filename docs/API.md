# API 格式

前端（`js/api.js`）會呼叫下面兩支 API。後端只要照這個格式回 JSON，地圖就能直接顯示。
所有欄位都可以省略；省略的部分前端會顯示「尚無資料」。

代碼用內政部的行政區代碼（地圖資料內建）：

- 縣市：`COUNTYCODE`，例如高雄市 `64000`
- 鄉鎮市區：`TOWNCODE`，例如高雄市新興區 `64000060`

在網頁的瀏覽器 console 輸入 `TW.listCodes('高雄市')` 可以查到某縣市所有區的代碼。

---

## `GET /api/overview`

地圖上色用。進網頁時呼叫一次，資料量要小，只放價格。

```json
{
  "updated": "2026 Q3",
  "counties": {
    "64000": { "price": 30.0, "change": 5.0 }
  },
  "towns": {
    "64000060": { "price": 32.0, "change": 4.0 }
  }
}
```

| 欄位 | 型別 | 說明 |
| --- | --- | --- |
| `counties[COUNTYCODE].price` | number | 近十二個月每坪中位數（萬元） |
| `counties[COUNTYCODE].mean` | number | 同期每筆每坪單價的算術平均數（萬元） |
| `counties[COUNTYCODE].change` | number | 近一年漲跌幅（%） |
| `counties[COUNTYCODE].count` | number | 計算兩項單價統計用的成交筆數 |
| `towns[TOWNCODE].price` | number | 近十二個月每坪中位數（萬元） |
| `towns[TOWNCODE].mean` | number | 同期每筆每坪單價的算術平均數（萬元） |
| `towns[TOWNCODE].change` | number | 近一年漲跌幅（%） |
| `towns[TOWNCODE].count` | number | 計算兩項單價統計用的成交筆數 |
| `updated` | string | 資料時間 |

有任何一筆 `price`，地圖就會改成依房價上色並顯示色階圖例。

---

## `GET /api/towns/{TOWNCODE}`

點進某一區時呼叫，用來填右側四個框。房價和政策建設都沒有時回 **404**，前端會顯示「尚無資料」。

```json
{
  "code": "64000060",
  "price": 32.0,
  "change": 4.0,
  "updated": "實價登錄 2025-09-04 ~ 2026-09-03（成屋買賣中位數）",
  "county_name": "高雄市",
  "history": [["2021Q4", 26.8, 412], ["2022Q1", 27.5, 380]],
  "county_history": [["2021Q4", 22.7, 3001], ["2022Q1", 23.1, 2890]],
  "policies": [
    { "title": "政策名稱", "kind": "政策", "date": "2024-09-20", "direction": "抑制",
      "scope": "全國", "issuer": "中央銀行", "desc": "說明", "source": "https://…" }
  ],
  "presale": [
    { "name": "建案名稱", "road": "鳳七路", "first": "2026-07-20", "last": "2026-08-10", "units": 15,
      "price": 47.3, "type": "住宅大樓(11層含以上有電梯)", "floors": 14, "before_window": false }
  ],
  "projects": [
    { "name": "建設名稱", "type": "捷運", "direction": "利多", "scope": "本區", "desc": "說明",
      "source": "https://…",
      "milestones": [{ "label": "動工", "date": "2023-03", "status": "已完成" }] }
  ],
  "forecast": {
    "label": "看漲 +3%",
    "text": "說明文字",
    "history": [28.0, 28.6, 29.1, 29.8, 30.4],
    "predict": [31.0, 31.4]
  }
}
```

| 框 | 用到的欄位 |
| --- | --- |
| 當前價格 | `price`、`mean`、`change`、`updated`；走勢圖用 `history`（本區每季中位數：季、萬元/坪、筆數）、`county_history`（虛線），並把 `policies`、`projects` 裡有日期的項目畫成節點 |
| 適用政策 | `policies[]`：中央（`scope` = 全國）＋本縣市；來自 `backend/data/events.csv` |
| 相關建案 | `projects[]`：公共建設，本區優先，再來是全縣市性的建設；`milestones` 畫成時間軸。`presale[]`：實價登錄預售屋整理出的新建案（`pipeline/price.py` 產生 `backend/data/presale.json`），新的在前 |
| 走勢預測 | `forecast.label`（標題列摘要）、`forecast.text`、`forecast.history`（實線）、`forecast.predict`（虛線，接在 history 後面） |

`history` 由 `pipeline/price.py` 產生（寫進 `backend/data/data.json`，同時輸出 `price_data/output/quarterly_summary.csv`）。

---

## `GET /api/projects`

地圖上的建設標記用，網站一開啟就會讀一次。每個建設一筆：

```json
[
  { "id": "J013", "name": "高雄捷運黃線", "type": "捷運", "direction": "利多",
    "towns": ["64000120", "64000180"], "counties": [],
    "coords": [[[383.62, 571.08], [384.75, 567.65]]], "done": false,
    "milestones": [{ "label": "動工", "date": "2023-03", "status": "已完成" }] }
]
```

- `towns`：經過的行政區代碼（依 `events.csv` 的「行政區」順序）
- `counties`：只知道縣市、不知道哪一區的建設
- `coords`：實際位置，來自 `backend/data/project_coords.csv`（`編號,名稱,座標`，座標寫「緯度,經度;緯度,經度」，路線分好幾段用 `|` 隔開），後端已換成地圖座標。有座標的建設，圓章畫在真正的位置、路線畫出實際走向；沒有座標的才退回畫在行政區地名下方
- `done`：沒有「預計」的節點、且最後一個節點是通車／完工／啟用等，代表已蓋完，地圖上不畫（行政區走勢圖仍會顯示這段歷史）
- 社宅不列入建設（`pipeline/events.py` 自動抓新聞時也會排除）

---

## 前端設定

後端網址設定在 `js/api.js` 開頭的 `API_BASE`：

```js
const API_BASE = "";   // 前後端在同一台伺服器就留空；分開部署時填後端網址
```

網站要透過伺服器開啟（`run.py` → 1. 啟動網站），直接雙擊 `frontend/index.html` 會讀不到房價資料。
