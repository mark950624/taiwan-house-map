# 台灣房價地圖

全台縣市 → 鄉鎮市區 → 單一區的互動地圖，顯示每坪均價、交通（台鐵、高鐵、捷運、國道），
以及每一區的當前價格、適用政策、相關建案、走勢預測。

## 專案結構

```
index.html          網頁入口
css/style.css       樣式
js/config.js        前端設定（後端網址）
js/api.js           前端 API 層：有後端就呼叫，沒有就讀 data/price-data.js
js/map.js           地圖、動畫、互動
data/taiwan-towns.js  行政區界線
data/transit.js       交通圖層
data/price-data.js    沒有後端時用的本地資料
lib/                  d3、topojson
run.py              一鍵啟動（VS Code 按 ▶ 或 F5）
render.yaml         Render 部署設定
requirements.txt    部署時安裝的套件（指向 backend/requirements.txt）
vscode-config/      選用的 VS Code F5 設定（改名成 .vscode 才會生效）
backend/            Python FastAPI 後端
  app.py            API 路由＋提供網頁
  schemas.py        回傳格式
  repository.py     資料存取（之後在這裡接資料庫）
  sample_data.json  示範用假資料
docs/API.md         API 格式文件
```

## 執行方式（VS Code）

**最簡單：** 在 VS Code 打開 `run.py`，按右上角的 ▶（Run Python File）。
第一次會自動安裝套件，接著啟動伺服器並打開瀏覽器 <http://127.0.0.1:8000>。

**或按 F5：** 打開 `run.py` 後按 F5，選「Python 偵錯工具 → Python 檔案」，就能在 `backend/` 的程式裡下中斷點除錯。
（想每次按 F5 直接啟動，把 `vscode-config` 資料夾改名成 `.vscode`。）

- 停止：在終端機按 Ctrl+C
- 改了 `backend/` 的程式存檔後會自動重新載入；改前端檔案只要重新整理瀏覽器
- API 互動文件：<http://127.0.0.1:8000/docs>
- 8000 埠被占用時會自動改用 8001、8002…，網址以終端機顯示的為準
- 示範資料只有「高雄市新興區」有完整內容，可以點進去看右側四個框的效果

只想看前端的話，也可以直接雙擊 `index.html`（這時不會呼叫後端，價格讀 `data/price-data.js`）。

## 接真正的資料

只要改 `backend/repository.py` 的 `get_overview()` 和 `get_town_detail()`，
讓它們從資料庫或爬蟲結果回傳 `docs/API.md` 規定的格式即可，前端不用改。

## 部署成公開網站（GitHub＋Render，免費）

1. 把**這個資料夾**（`index.html` 所在那層）上傳成一個 GitHub repository
2. 到 <https://render.com> 用 GitHub 登入 → **New → Blueprint** → 選這個 repo
3. Render 會讀 `render.yaml` 自動安裝並啟動，完成後給你 `https://xxxx.onrender.com` 網址
4. 之後每次 push 到 GitHub，Render 會自動重新部署

注意：免費方案閒置 15 分鐘會休眠，下一個人打開要等約 1 分鐘喚醒；
伺服器上的檔案在重新部署時會被清掉，所以資料庫要用 Render Postgres，
或把整理好、只讀的 SQLite 檔一起放進 repo。

前後端分開部署時：前端放 GitHub Pages / Netlify，`js/config.js` 的 `apiBase` 填後端網址，
後端設定環境變數 `CORS_ORIGINS=https://你的前端網址`。

## 資料來源

- 行政區界線：內政部（政府資料開放授權條款第 1 版），經 taiwan-atlas 轉檔
- 國道：交通部高速公路局「高速公路里程樁」開放資料
- 軌道線形與車站：交通部 TDX 運輸資料流通服務、© OpenStreetMap 貢獻者（ODbL）
