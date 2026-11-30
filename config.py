"""專案共用設定：所有檔案路徑集中在這裡

搬資料夾或改檔名時只要改這一份，網站後端（backend/）和資料更新程式（pipeline/）都讀這裡。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent              # 專案根目錄（run.py 所在的資料夾）

# ── 網站前端（瀏覽器載入的檔案，伺服器直接提供） ──
FRONTEND_DIR = ROOT / "frontend"
FRONTEND_INDEX = FRONTEND_DIR / "index.html"
FRONTEND_STATIC = ("css", "js", "data", "lib")      # 只開放這些子資料夾給瀏覽器
TOWNS_TOPO = FRONTEND_DIR / "data" / "taiwan-towns.js"   # 縣市／行政區邊界（也用來對照行政區代碼）

# ── 網站資料（後端讀、pipeline 寫；會一起推上 GitHub） ──
SITE_DATA_DIR = ROOT / "backend" / "data"
PRICE_JSON = SITE_DATA_DIR / "data.json"            # 各區每坪均價、走勢（price.py 產生）
PRESALE_JSON = SITE_DATA_DIR / "presale.json"       # 預售屋新建案（price.py 產生）
EVENTS_CSV = SITE_DATA_DIR / "events.csv"           # 政策與建設（events.py 產生，可手動改）
PROJECT_COORDS_CSV = SITE_DATA_DIR / "project_coords.csv"   # 建設實際位置（手動維護）

# ── 本機工作資料（不上傳 GitHub，見 .gitignore） ──
LOCAL_DIR = ROOT / "price_data"
RAW_DIR = LOCAL_DIR / "raw"                         # 實價登錄原始 zip
OUTPUT_DIR = LOCAL_DIR / "output"                   # 整理好的 CSV（給人看、給 Excel 開）
NEWS_SEEN_JSON = LOCAL_DIR / "news_seen.json"       # 判讀過的新聞，避免重複送給模型
EVENTS_REVIEW_CSV = LOCAL_DIR / "events_review.csv"  # 模型信心不足、待人工確認的事件
