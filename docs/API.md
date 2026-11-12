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
| `counties[COUNTYCODE].price` | number | 每坪均價（萬元） |
| `counties[COUNTYCODE].change` | number | 近一年漲跌幅（%） |
| `towns[TOWNCODE].price` | number | 每坪均價（萬元） |
| `towns[TOWNCODE].change` | number | 近一年漲跌幅（%） |
| `updated` | string | 資料時間 |

有任何一筆 `price`，地圖就會改成依房價上色並顯示色階圖例。

---

## `GET /api/towns/{TOWNCODE}`

點進某一區時呼叫，用來填右側四個框。查無資料時回 **404**，前端會顯示「尚無資料」。

```json
{
  "code": "64000060",
  "price": 32.0,
  "change": 4.0,
  "updated": "2026 Q3",
  "policies": [
    { "title": "政策名稱", "desc": "對此區的影響" }
  ],
  "projects": [
    { "name": "建案或建設名稱", "desc": "預計完工時間等" }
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
| 當前價格 | `price`、`change`、`updated`（另外會拿 overview 裡的縣市均價算「相對全市」） |
| 適用政策 | `policies[]`：`title`、`desc` |
| 相關建案 | `projects[]`：`name`、`desc` |
| 走勢預測 | `forecast.label`（標題列摘要）、`forecast.text`、`forecast.history`（實線）、`forecast.predict`（虛線，接在 history 後面） |

---

## 前端設定

`js/config.js`：

```js
window.APP_CONFIG = {
  apiBase: "",     // 同網址就留空；前後端分開時填後端網址，例如 "https://api.example.com"
  useApi: true,    // false = 不呼叫後端，只讀 data/price-data.js
};
```

連不到後端時，前端會自動改讀 `data/price-data.js`，所以沒開後端也能看地圖。
