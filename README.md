# 台灣房價地圖

全台縣市 → 鄉鎮市區 → 單一區的互動地圖：依每坪均價上色，顯示台鐵、高鐵、捷運、國道，
以及每一區的當前價格、適用政策、相關建案、走勢預測。房價資料來自內政部實價登錄。

線上網站：<https://taiwan-house-map.onrender.com>

## 怎麼執行（VS Code）

打開 `run.py`，按右上角 ▶（Run Python File），選：

1. **啟動網站**：開伺服器並打開瀏覽器 <http://127.0.0.1:8000>
2. **更新房價資料**：下載實價登錄最近 5 年 → 去重 → 輸出 CSV → 更新網站資料

第一次執行會自動安裝套件（`requirements.txt`）。停止按 Ctrl+C。

也可以在終端機直接指定：`python run.py web`、`python run.py price --latest 8`、`python run.py price --offline`。

> 網站要透過伺服器開，直接雙擊 `index.html` 會讀不到房價資料。

## 專案結構

```
run.py              一鍵啟動（網站 / 更新房價）
price.py            房價資料：實價登錄下載、解析、去重、統計、寫回網站（全部在這一個檔）
requirements.txt    要安裝的套件

index.html          網頁骨架
css/style.css       外觀與動畫
js/map.js           地圖、縮放、浮起、交通圖層、依房價上色、右側四個資訊框
js/api.js           跟後端要資料（後端網址在最上面的 API_BASE）
lib/                d3、topojson（別人寫好的套件）
data/taiwan-towns.js  縣市、鄉鎮市區邊界
data/transit.js       台鐵、高鐵、捷運、國道

backend/app.py      FastAPI 伺服器：提供網頁與 API、不讓搜尋引擎收錄
backend/repository.py  資料存取（之後接資料庫只改這裡）
backend/schemas.py  API 回傳格式
backend/data.json   各區房價（price.py 自動產生）

docs/API.md         API 格式文件
price_data/         price.py 的資料夾（檔案很大，不上傳 GitHub）
  raw/              下載的實價登錄 zip
  output/           整理好的 CSV
```

## 房價資料（price.py）

1. 下載最近 20 季（5 年）實價登錄到 `price_data/raw/`，下載過的不重抓
2. 整理每一筆成交：地址、交易日期、樓層、坪數、總價、扣掉車位後的每坪單價、屋齡、格局…
3. **去除重複**
   - 同一個實價登錄編號出現在不同季 → 只留最新的
   - 同一間房子先登錄「預售屋」、交屋後又登錄「買賣」→ 同區、同地址、同樓層，
     坪數差 ≤ 0.5 坪、總價差 ≤ 3% 就當同一間，只留成屋買賣
   - 同一層、同坪數但編號不同的兩戶會保留（是不同的房子）
4. 輸出到 `price_data/output/`（Excel 開中文不會亂碼）
   - `transactions.csv` 每一筆成交、`duplicates.csv` 被刪掉的重複（附原因）
   - `district_summary.csv` / `county_summary.csv` 各區、各縣市最近 12 個月每坪均價
   - `yearly_summary.csv` 每一年的每坪均價（看 5 年走勢）
5. 更新 `backend/data.json`，網站地圖依每坪均價上色

**均價算法：** 成屋買賣、住宅類（大樓、華廈、公寓、透天、套房）、排除特殊交易（親友、員工、瑕疵、凶宅等），
最近 12 個月每坪單價的**中位數**；成交少於 3 筆的區不給價格（灰色）；漲跌跟再前 12 個月比。
規則都在 `price.py` 最上面的「設定」區。

第一次下載會自動安裝 `truststore`，讓 Python 用 Windows 的憑證驗證政府網站。
下載不了時，到 <https://plvr.land.moi.gov.tw/DownloadOpenData> 下載「非本期」CSV 格式的 zip，
放進 `price_data/raw/`，再執行 `python run.py price --offline`。

## 更新線上網站

把改過的檔案傳上 GitHub（repo 最外層），Render 會自動重新部署，約 1 分鐘。
更新房價後只要傳 `backend/data.json`。`price_data/` 不用傳。

免費方案閒置 15 分鐘會休眠，下一個人打開要等約 1 分鐘（網頁會顯示「伺服器喚醒中」）。

## 資料來源

- 房價：內政部不動產交易實價查詢服務網（政府資料開放授權條款第 1 版）
- 行政區界線：內政部（政府資料開放授權條款第 1 版），經 taiwan-atlas 轉檔
- 國道：交通部高速公路局「高速公路里程樁」開放資料
- 軌道線形與車站：交通部 TDX 運輸資料流通服務、© OpenStreetMap 貢獻者（ODbL）
