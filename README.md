# 台灣房價地圖

全台縣市 → 鄉鎮市區 → 單一區的互動地圖：依每坪均價上色，顯示台鐵、高鐵、捷運、國道，
以及每一區的當前價格、適用政策、相關建案、走勢預測。房價資料來自內政部實價登錄。

線上網站：<https://taiwan-house-map.onrender.com>

## 怎麼執行（VS Code）

打開 `run.py`，按右上角 ▶（Run Python File），選：

1. **啟動網站**：開伺服器並打開瀏覽器 <http://127.0.0.1:8000>
2. **更新房價資料**：下載實價登錄最近 5 年 → 去重 → 輸出 CSV → 更新網站資料
3. **更新政策與建設**：抓新聞 → 本機 Ollama 判讀 → 更新 `backend/data/events.csv`

第一次執行會自動安裝套件（`requirements.txt`）。停止按 Ctrl+C。

也可以在終端機直接指定：`python run.py web`、`python run.py price --latest 8`、`python run.py price --offline`。

> 網站要透過伺服器開，直接雙擊 `frontend/index.html` 會讀不到房價資料。

## 專案結構

```
run.py                一鍵啟動（網站 / 更新房價 / 更新政策與建設）
config.py             所有檔案路徑集中在這裡（搬檔案只改這一份）
requirements.txt      要安裝的套件

frontend/             網頁（瀏覽器載入的檔案）
  index.html          網頁骨架
  css/style.css       外觀與動畫
  js/map.js           地圖、縮放與滾輪切換、交通圖層、建設標記、右側資訊框、走勢圖
  js/api.js           跟後端要資料（後端網址在最上面的 API_BASE）
  lib/                d3、topojson（別人寫好的套件）
  data/taiwan-towns.js  縣市、鄉鎮市區邊界
  data/transit.js       台鐵、高鐵、捷運、國道

backend/              FastAPI 伺服器（Render 啟動 backend.app:app）
  app.py              提供網頁與 API、不讓搜尋引擎收錄
  repository.py       資料存取（之後接資料庫只改這裡）
  schemas.py          API 回傳格式
  data/               網站資料（會推上 GitHub）
    data.json         各區房價與季走勢（pipeline/price.py 產生）
    presale.json      預售屋新建案（pipeline/price.py 產生）
    events.csv        政策、建設、里程碑（pipeline/events.py 更新，也可以用 Excel 直接改）
    project_coords.csv  建設實際位置（手動維護；捷運路線取自 OpenStreetMap）

pipeline/             資料更新程式（透過 run.py 執行）
  price.py            房價：實價登錄下載、解析、去重、統計、寫回網站
  events.py           政策與建設：抓新聞、Ollama 判讀、合併去重、寫回網站

docs/API.md           API 格式文件
price_data/           本機工作資料（檔案很大，不上傳 GitHub）
  raw/                下載的實價登錄 zip
  output/             整理好的 CSV（各區／縣市／季別均價、預售建案…）
  news_seen.json      已判讀過的新聞（避免重複送給模型）
  events_review.csv   模型信心不足、需要人看一下的新聞
```

## 房價資料（pipeline/price.py）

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
   - `quarterly_summary.csv` 每一季的每坪均價（網站走勢圖用）、`presale_projects.csv` 預售屋新建案
5. 更新 `backend/data/data.json`（地圖上色、走勢圖）與 `backend/data/presale.json`（新建案）

**均價算法：** 成屋買賣、住宅類（大樓、華廈、公寓、透天、套房）、排除特殊交易（親友、員工、瑕疵、凶宅等），
最近 12 個月每坪單價的**中位數**；成交少於 3 筆的區不給價格（灰色）；漲跌跟再前 12 個月比。
規則都在 `pipeline/price.py` 最上面的「設定」區。

第一次下載會自動安裝 `truststore`，讓 Python 用 Windows 的憑證驗證政府網站。
下載不了時，到 <https://plvr.land.moi.gov.tw/DownloadOpenData> 下載「非本期」CSV 格式的 zip，
放進 `price_data/raw/`，再執行 `python run.py price --offline`。

## 政策與建設（pipeline/events.py）

1. 抓資料，分兩層：
   - **官方**（優先）
     - 中央：行政院「本院新聞」「部會新聞」（各部會新聞稿，含中央銀行、財政部）「院會決議」，
       內政部「新聞發布」（含國土管理署住宅政策）「法規命令發布」的 RSS
     - 地方：在 22 縣市政府網域內搜尋社宅、房屋稅、補貼、都更危老、重大建設（例如 `site:gov.taipei 社會住宅`）
   - **新聞**：「全國房市政策」與「每個縣市 × 捷運/重大建設/科學園區/房屋稅社宅/高鐵重劃」等 121 組關鍵字，
     抓 Google 新聞與 Bing 新聞的 RSS
2. 粗篩：標題要有「動工、通車、核定、管制、囤房稅、社宅…」等字（官方新聞稿量大，要有「房、住宅、捷運、都更…」等字），
   且在時間範圍內（預設 30 天，第一次 180 天）
3. 交給本機 Ollama 模型判讀，輸出固定格式 JSON：政策／建設／事件、縣市、行政區、日期、里程碑、對房價的方向、信心度
   - 房仲行情評論、建案廣告、還在「研議」「爭取」的不算
4. 合併去重
   - 政策：同縣市（或都是全國）、名稱相似且日期接近 → 同一筆，只補來源；名稱裡的數字不同（第一波／第七波）不會被併在一起
   - 建設：同縣市、名稱相似 → 同一項建設，只新增里程碑；原本「預計」的節點真的發生了，會改成「已完成」
   - 行政區名稱用地圖資料檢查，對不上的丟掉
   - 官方先判讀、新聞後判讀；同一件事先前只有新聞、後來官方也發布 → 日期改用官方的，「來源方式」改成「官方」
   - 人工整理的資料不會被改日期，只會補上來源
5. 信心度 ≥ 0.7 直接寫進 `backend/data/events.csv`；不足的放 `price_data/events_review.csv`
6. 每判讀 20 則存檔一次，可以隨時 Ctrl+C 中斷，下次從沒判讀過的接著做

**events.csv 格式：** 一列一個節點。「來源方式」分人工／官方／新聞。政策、事件一列一筆；建設是一個里程碑一列，同一項建設每一列的「編號」相同。
行政區多個用「、」分隔，跨縣市寫成「台北市中正區、新北市中和區」；來源多個網址用空白分隔。
用 Excel 改完請存成「CSV UTF-8」，跑程式前先關掉 Excel（開著時檔案會被鎖住，程式會等你關掉再存）。

**回補過去的地方政策（只需跑一次）：** `python run.py events --backfill`，
22 縣市 × 5 類（房屋稅、社宅、租金與購屋補貼、都更危老、住宅政策）× 2020 年至今，逐年搜尋 Google 新聞，
大約 1~2 小時，可以中斷後再跑同一行接著做。只想補某年以後：`--backfill --from-year 2023`。

**第一次使用：** 到 <https://ollama.com/download> 安裝 Ollama，終端機執行 `ollama pull qwen2.5:14b`（約 9GB），
再執行 `python run.py events`。電腦跑不動時可改用 `--model qwen2.5:7b`（較快、判讀較粗）。
試跑可以加 `--limit 30 --dry-run`（只判讀 30 則、不寫檔）。

## 更新線上網站

把改過的檔案推上 GitHub，Render 會自動重新部署，約 1 分鐘。
更新房價後只要傳 `backend/data/data.json` 和 `backend/data/presale.json`；更新政策與建設後傳 `backend/data/events.csv`。`price_data/` 不用傳。

免費方案閒置 15 分鐘會休眠，下一個人打開要等約 1 分鐘（網頁會顯示「伺服器喚醒中」）。

## 資料來源

- 房價：內政部不動產交易實價查詢服務網（政府資料開放授權條款第 1 版）
- 政策與建設：行政院、內政部 RSS，各縣市政府網站公告，以及各新聞來源（每一筆都附原始連結），經本機 Ollama 模型自動判讀
- 行政區界線：內政部（政府資料開放授權條款第 1 版），經 taiwan-atlas 轉檔
- 國道：交通部高速公路局「高速公路里程樁」開放資料
- 軌道線形與車站：交通部 TDX 運輸資料流通服務、© OpenStreetMap 貢獻者（ODbL）
