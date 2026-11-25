"""政策與建設自動更新：抓新聞 → 本機 Ollama 判讀 → 合併進 backend/events.csv

流程
  ① 抓資料（官方優先）：
     官方－中央：行政院「本院新聞」「部會新聞」（含中央銀行、財政部等各部會）「院會決議」、
                 內政部「新聞發布」「法規命令發布」的 RSS
     官方－地方：在 22 縣市政府網域內搜尋（例如 site:gov.taipei 社會住宅），直接找市府公告
     新聞：Google 新聞＋Bing 新聞 RSS，用「全國房市政策」與「各縣市建設/政策」關鍵字搜尋
     同一件事官方和新聞都有時，以官方的日期為準
  ② 粗篩：只留下標題含「動工、通車、管制、囤房稅、社宅…」等字、且在時間範圍內的新聞
  ③ 判讀：交給本機 Ollama 模型，輸出固定格式的 JSON（是不是政策/建設/事件、哪個縣市、哪些區、日期、方向）
  ④ 合併：同一項建設的多則新聞併成一筆（只新增里程碑），同一項政策不重複；區名用地圖資料檢查
  ⑤ 輸出：backend/events.csv（網站與程式都讀這一份，可以直接用 Excel 開、改）
          信心度不足的放到 price_data/events_review.csv 給人確認
     判讀途中每 20 則就存一次，中斷（Ctrl+C）也不會白跑，下次從沒判讀過的接著做

events.csv 格式（一列一個節點）
  政策、事件：一列一筆
  建設：一個里程碑一列，同一項建設的每一列「編號」相同（例如台中捷運藍線有 3 個里程碑 → 3 列 J011）
  行政區：多個用「、」分隔；跨縣市的寫成「台北市中正區、新北市中和區」
  來源：多個網址用空白分隔
  在 Excel 裡改完請存成「CSV UTF-8」，而且跑程式前要先關掉 Excel（Excel 開著時檔案會被鎖住）

第一次使用
  1. 安裝 Ollama：https://ollama.com/download
  2. 下載模型（中文表現好、約 9GB）：ollama pull qwen2.5:14b
  3. VS Code 執行 run.py → 選 3；或 python events.py

常用參數
  python events.py                  抓最近 30 天（第一次跑抓 180 天）
  python events.py --days 365       指定往回抓幾天
  python events.py --model qwen2.5:7b   換模型（電腦較慢時可改用較小的 7b）
  python events.py --limit 50       最多送幾則新聞給模型（先試跑用）
  python events.py --dry-run        只顯示會新增什麼，不寫檔
  python events.py --backfill       回補：逐年回頭搜尋 2020 年以後的地方政策（只需跑一次，約 1~2 小時）
  python events.py --backfill --from-year 2023   只回補 2023 年以後
  python events.py --recheck        用最新規則重新檢查已自動加入的資料（去掉重複、空泛、無關的；不需要 Ollama）

已判讀過的新聞會記在 price_data/news_seen.json，下次不會重複送給模型。
"""
import argparse
import concurrent.futures
import csv
import difflib
import email.utils
import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import price  # 共用：專案路徑、norm_text、行政區代碼、HTTPS 憑證設定

# ════════════════════════════════════════════════════════════════
# 1. 設定
# ════════════════════════════════════════════════════════════════
ROOT = price.ROOT
EVENTS_CSV = ROOT / "backend" / "events.csv"
OLD_JSON = ROOT / "backend" / "events.json"              # 舊版格式，第一次執行會自動轉成 CSV 後刪掉
OLD_DOC_CSV = ROOT / "docs" / "政策與建設整理.csv"         # 舊版的表格輸出，已不需要
CHECKPOINT_EVERY = 20
BACKFILL_FROM = 2020
REVIEW_CSV = ROOT / "price_data" / "events_review.csv"
SEEN_JSON = ROOT / "price_data" / "news_seen.json"

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
DEFAULT_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:14b")
MIN_CONFIDENCE = 0.7            # 模型信心度低於這個 → 放進待確認清單，不直接上網站
FIRST_RUN_DAYS = 180
DEFAULT_DAYS = 30
FETCH_WORKERS = 4
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) taiwan-house-map/1.0"}

COUNTIES = ["台北市", "新北市", "桃園市", "台中市", "台南市", "高雄市", "基隆市", "新竹市", "嘉義市",
            "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣", "嘉義縣", "屏東縣", "宜蘭縣", "花蓮縣",
            "台東縣", "澎湖縣", "金門縣", "連江縣"]

NATIONAL_QUERIES = ["央行 選擇性信用管制", "央行 房貸成數", "央行 升息 OR 降息 房市", "囤房稅", "房地合一稅",
                    "青安貸款", "平均地權條例", "社會住宅 政策", "都更 危老 獎勵 新制", "內政部 住宅政策 新制",
                    "銀行法72-2 房貸"]
COUNTY_QUERY_TEMPLATES = ["{c} 捷運", "{c} 重大建設 房價", "{c} 科學園區 OR 設廠 OR 產業園區",
                          "{c} 房屋稅 OR 囤房稅 OR 社宅 OR 租金補貼 OR 購屋補貼", "{c} 高鐵 OR 鐵路 OR 交流道 OR 重劃區"]
# 回補用：地方政策（Google 新聞支援 after:/before: 日期範圍，逐年各搜一次）
BACKFILL_TEMPLATES = ["{c} 房屋稅 自治條例 OR 囤房稅 稅率", "{c} 社會住宅 OR 社宅 興建", "{c} 租金補貼 OR 購屋補貼 OR 青年 購屋",
                      "{c} 都更 OR 危老 獎勵", "{c} 住宅政策 OR 容積獎勵 OR 公辦都更"]

# 官方來源（RSS 網址在各機關的「RSS 訂閱」頁面查得到）
OFFICIAL_FEEDS = [
    ("行政院 本院新聞", "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=3"),
    ("行政院 部會新聞", "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=4"),   # 各部會新聞稿，含中央銀行、財政部
    ("行政院 院會決議", "https://www.ey.gov.tw/RSS_Content.aspx?ModuleType=6"),
    ("內政部 新聞發布", "https://www.moi.gov.tw/OpenData.aspx?SN=76F358C679FAD4CF"),  # 含國土管理署（住宅政策）
    ("內政部 法規命令發布", "https://www.moi.gov.tw/OpenData.aspx?SN=B55985D8C9CDC53A"),
]
# 各縣市政府網域：用搜尋引擎限定在市府網站內搜尋（各縣市沒有統一的 RSS）
GOV_SITES = {"台北市": "gov.taipei", "新北市": "ntpc.gov.tw", "桃園市": "tycg.gov.tw", "台中市": "taichung.gov.tw",
             "台南市": "tainan.gov.tw", "高雄市": "kcg.gov.tw", "基隆市": "klcg.gov.tw", "新竹市": "hccg.gov.tw",
             "嘉義市": "chiayi.gov.tw", "新竹縣": "hsinchu.gov.tw", "苗栗縣": "miaoli.gov.tw", "彰化縣": "chcg.gov.tw",
             "南投縣": "nantou.gov.tw", "雲林縣": "yunlin.gov.tw", "嘉義縣": "cyhg.gov.tw", "屏東縣": "pthg.gov.tw",
             "宜蘭縣": "e-land.gov.tw", "花蓮縣": "hl.gov.tw", "台東縣": "taitung.gov.tw", "澎湖縣": "penghu.gov.tw",
             "金門縣": "kinmen.gov.tw", "連江縣": "matsu.gov.tw"}
GOV_SITE_QUERIES = ["社會住宅", "房屋稅 差別稅率", "租金補貼 OR 購屋補貼", "都市更新 OR 危老 獎勵", "捷運 OR 重大建設 動工"]
# 官方新聞稿量很大、大多跟房市無關 → 標題要有這些字才送給模型
OFFICIAL_KEYWORDS = ["房", "住宅", "不動產", "信用管制", "青安", "社宅", "都更", "都市更新", "危老", "囤房", "平均地權",
                     "租金補貼", "購屋", "捷運", "鐵路", "高鐵", "科學園區", "產業園區", "重劃", "區段徵收", "都市計畫",
                     "容積", "地價稅", "選擇性信用"]

# 標題至少要有其中一個字，才送給模型（省時間）
TITLE_KEYWORDS = ["動工", "開工", "動土", "通車", "完工", "核定", "拍板", "定案", "量產", "設廠", "進駐", "啟用",
                  "管制", "成數", "限貸", "升息", "降息", "鬆綁", "稅", "補貼", "青安", "社宅", "社會住宅",
                  "都更", "危老", "重劃", "條例", "新制", "上路", "地震", "捷運", "高鐵", "園區", "台積電",
                  "交流道", "延伸", "招標", "決標", "環評", "獎勵", "容積", "租金", "自治", "住宅", "公辦"]

POLICY_DIR = ["抑制", "支撐", "中性"]
PROJECT_DIR = ["利多", "利空"]
PROJECT_TYPES = ["捷運", "高鐵", "鐵路", "道路", "產業", "重劃區", "都更"]   # 只收會影響房價的類型（社宅不收）
TYPE_ALIASES = {"產業園區": "產業", "科學園區": "產業", "設廠": "產業", "社會住宅": "社宅", "都市更新": "都更",
                "危老": "都更", "輕軌": "捷運", "橋梁": "道路", "交流道": "道路", "公路": "道路", "鐵路高架化": "鐵路"}
# 里程碑必須是具體動作；同一類的節點在同一項建設裡 30 天內只留一筆
MILESTONE_CLASSES = {
    "規劃": ["核定", "拍板", "定案", "審議通過", "環評通過", "都市計畫公告", "公告實施", "細部計畫"],
    "發包": ["決標", "簽約", "發包"],
    "動工": ["動工", "開工", "動土", "破土"],
    "營運": ["通車", "啟用", "營運", "量產", "試營運", "招租", "入住", "開放申請"],   # 放在完工前：「完工通車」算通車
    "完工": ["完工", "竣工", "落成"],
    "進駐": ["設廠", "進駐", "購地", "投資"],
}
# 有這些字的不算里程碑（沒有具體進展）
VAGUE_WORDS = ["遙遙無期", "延宕", "延後", "落後", "卡關", "爭取", "可望", "研議", "曝光", "推進", "關注", "衝", "傳出",
               "評估", "規劃中", "盼", "拚"]
# 從名稱推斷建設類型（模型沒給或給錯時用），順序有意義：先比對越具體的
TYPE_RULES = [
    ("社宅", ["社宅", "社會住宅", "好宅", "安居", "好室", "青年住宅", "可負擔住宅"]),
    ("都更", ["都更", "都市更新", "危老"]),
    ("捷運", ["捷運", "輕軌"]),
    ("高鐵", ["高鐵"]),
    ("鐵路", ["鐵路", "台鐵", "車站", "雙軌"]),
    ("重劃區", ["重劃", "特定區", "新市鎮", "區段徵收"]),
    ("產業", ["產業園區", "科學園區", "科技園區", "產專", "園區", "設廠", "台積電", "晶圓", "封裝"]),
    ("道路", ["交流道", "快速道路", "快速公路", "大橋", "橋梁", "聯絡道", "國道", "台\\d+線"]),
]
POLICY_CAT_RULES = [("信用管制", ["信用管制", "成數", "限貸", "寬限期"]), ("利率", ["升息", "降息", "利率"]),
                    ("購屋補貼", ["青安", "購屋貸款", "購屋補貼", "利息補貼"]), ("稅制", ["稅"]),
                    ("都更危老", ["都更", "都市更新", "危老"]), ("住宅供給", ["社宅", "社會住宅", "住宅", "租金補貼"]),
                    ("交易管制", ["平均地權", "預售屋", "換約", "私法人"])]
# 一般公共設施：不影響房價判斷，直接排除
PUBLIC_WORDS = ["運動中心", "美術館", "圖書館", "博物館", "廳舍", "派出所", "分局", "公所", "污水", "下水道", "球場",
                "傳習中心", "轉運站", "市場", "活動中心", "長照", "托育", "學校", "國小", "國中"]
POLICY_CATS = ["信用管制", "利率", "稅制", "購屋補貼", "交易管制", "資訊揭露", "住宅供給", "都更危老", "災後重建", "其他"]


# ════════════════════════════════════════════════════════════════
# 2. 抓新聞（RSS）
# ════════════════════════════════════════════════════════════════
def _get(url: str, timeout=20, retries=3) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=price.ssl_context()) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503) or attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))          # 被限速 → 等一下再試
    raise RuntimeError("unreachable")


def _strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _parse_date(s: str) -> Optional[date]:
    try:
        return email.utils.parsedate_to_datetime(s).date()
    except (TypeError, ValueError):
        return None


def google_news(query: str) -> List[dict]:
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(query)
           + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant")
    out = []
    for it in ET.fromstring(_get(url)).iter("item"):
        title = it.findtext("title") or ""
        src = it.findtext("source") or ""
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        out.append({"title": title.strip(), "url": it.findtext("link") or "", "snippet": "",
                    "source": src, "date": _parse_date(it.findtext("pubDate") or ""), "engine": "google",
                    "origin": "新聞"})
    return out


def bing_news(query: str) -> List[dict]:
    url = ("https://www.bing.com/news/search?format=rss&setlang=zh-hant&cc=tw&q=" + urllib.parse.quote(query))
    out = []
    for it in ET.fromstring(_get(url)).iter("item"):
        link = it.findtext("link") or ""
        real = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        src = ""
        for child in it:
            if child.tag.endswith("Source"):
                src = child.text or ""
        out.append({"title": (it.findtext("title") or "").strip(), "url": real,
                    "snippet": _strip_tags(it.findtext("description") or ""), "source": src,
                    "date": _parse_date(it.findtext("pubDate") or ""), "engine": "bing", "origin": "新聞"})
    return out


def official_feed(name: str, url: str) -> List[dict]:
    """政府機關 RSS（行政院、內政部）：description 常有完整內文，直接當摘要"""
    out = []
    for it in ET.fromstring(_get(url)).iter("item"):
        out.append({"title": (it.findtext("title") or "").strip(), "url": (it.findtext("link") or "").strip(),
                    "snippet": _strip_tags(it.findtext("description") or "")[:1500], "source": name,
                    "date": _parse_date(it.findtext("pubDate") or ""), "engine": "official", "origin": "官方"})
    return out


def gov_site_search(query: str, county: str) -> List[dict]:
    """限定在縣市政府網域內搜尋（Bing 網頁搜尋 RSS），結果是市府自己的公告頁"""
    url = "https://www.bing.com/search?format=rss&setlang=zh-hant&cc=tw&q=" + urllib.parse.quote(query)
    out = []
    for it in ET.fromstring(_get(url)).iter("item"):
        link = (it.findtext("link") or "").strip()
        if GOV_SITES[county] not in link:                      # 只要市府網域的結果
            continue
        out.append({"title": (it.findtext("title") or "").strip(), "url": link,
                    "snippet": _strip_tags(it.findtext("description") or ""), "source": f"{county}政府網站",
                    "date": _parse_date(it.findtext("pubDate") or ""), "engine": "gov", "origin": "官方",
                    "hint_county": county})
    return out


def fetch_official() -> List[dict]:
    items, failed = [], []
    print(f"① 官方來源：{len(OFFICIAL_FEEDS)} 個中央 RSS ＋ {len(GOV_SITES)} 縣市政府網站 × {len(GOV_SITE_QUERIES)} 類 …")
    for name, url in OFFICIAL_FEEDS:
        try:
            got = official_feed(name, url)
            items += got
        except Exception as e:
            failed.append(f"{name}（{type(e).__name__}）")
    jobs = [(f"site:{d} {q}", c) for c, d in GOV_SITES.items() for q in GOV_SITE_QUERIES]

    def run(job):
        q, c = job
        try:
            time.sleep(0.2)
            return gov_site_search(q, c)
        except Exception:
            return None

    n_fail_site = 0
    with concurrent.futures.ThreadPoolExecutor(FETCH_WORKERS) as ex:
        for res in ex.map(run, jobs):
            if res is None:
                n_fail_site += 1
            else:
                items += res
    uniq = {}
    for x in items:
        if x["title"]:
            uniq.setdefault(x["url"] or _title_key(x["title"]), x)
    print(f"  官方共 {len(uniq)} 則" + (f"；抓不到：{'、'.join(failed)}" if failed else "")
          + (f"；縣市網站搜尋失敗 {n_fail_site}/{len(jobs)} 次" if n_fail_site else ""))
    return list(uniq.values())


def build_queries() -> List[Tuple[str, Optional[str]]]:
    """(搜尋字串, 這個搜尋鎖定的縣市)"""
    qs = [(q, None) for q in NATIONAL_QUERIES]
    for c in COUNTIES:
        qs += [(t.format(c=c), c) for t in COUNTY_QUERY_TEMPLATES]
    return qs


def fetch_all(since: date) -> List[dict]:
    queries = build_queries()
    jobs = [(eng, q, c) for q, c in queries for eng in (google_news, bing_news)]
    items, failed = {}, 0

    def run(job):
        eng, q, c = job
        try:
            return [dict(x, query=q, hint_county=c) for x in eng(q)]
        except Exception:
            return None

    print(f"① 抓新聞：{len(queries)} 組關鍵字 × Google、Bing …")
    with concurrent.futures.ThreadPoolExecutor(FETCH_WORKERS) as ex:
        for i, res in enumerate(ex.map(run, jobs), 1):
            if res is None:
                failed += 1
            else:
                for x in res:
                    key = _title_key(x["title"])
                    old = items.get(key)
                    if old is None or (not old["snippet"] and x["snippet"]):   # 同一則優先留有摘要的
                        items[key] = x
            if i % 20 == 0 or i == len(jobs):
                print(f"\r  {i}/{len(jobs)} 次查詢，累計 {len(items)} 則（失敗 {failed}）", end="", flush=True)
    print()
    if failed == len(jobs):
        raise SystemExit("  ✗ 全部查詢都失敗，請確認網路連線（或公司/學校網路擋了 Google、Bing）。")
    return [x for x in items.values() if x["title"] and (x["date"] is None or x["date"] >= since)]


def fetch_backfill(from_year: int) -> List[dict]:
    """逐年搜尋各縣市地方政策（只用 Google；Bing 不支援日期範圍）"""
    today = date.today()
    jobs = []
    for c in COUNTIES:
        for t in BACKFILL_TEMPLATES:
            for y in range(from_year, today.year + 1):
                end = min(date(y + 1, 1, 1), today + timedelta(days=1))
                jobs.append((f"{t.format(c=c)} after:{y}-01-01 before:{end.isoformat()}", c))
    items, failed = {}, 0

    def run(job):
        q, c = job
        try:
            time.sleep(0.3)
            return [dict(x, query=q, hint_county=c) for x in google_news(q)]
        except Exception:
            return None

    print(f"① 回補：{len(COUNTIES)} 縣市 × {len(BACKFILL_TEMPLATES)} 類地方政策 × {today.year - from_year + 1} 年"
          f" = {len(jobs)} 次 Google 新聞搜尋 …")
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        for i, res in enumerate(ex.map(run, jobs), 1):
            if res is None:
                failed += 1
            else:
                for x in res:
                    items.setdefault(_title_key(x["title"]), x)
            if i % 20 == 0 or i == len(jobs):
                print(f"\r  {i}/{len(jobs)} 次查詢，累計 {len(items)} 則（失敗 {failed}）", end="", flush=True)
    print()
    if failed == len(jobs):
        raise SystemExit("  ✗ 全部查詢都失敗，請確認網路連線，或過一陣子再試（可能被 Google 暫時限速）。")
    return [x for x in items.values() if x["title"]]


def _title_key(t: str) -> str:
    return re.sub(r"[\W_]+", "", price.norm_text(t))[:40]


def prefilter(items: List[dict]) -> List[dict]:
    out = []
    for x in items:
        if x.get("origin") == "官方":
            if any(k in x["title"] for k in OFFICIAL_KEYWORDS):
                out.append(x)
        elif any(k in x["title"] for k in TITLE_KEYWORDS):
            out.append(x)
    return out


def fetch_article_text(url: str, limit=2500) -> str:
    """抓原文的段落文字（Bing 的連結是原始新聞網址；Google 的連結需要 JS 轉址，就不抓）"""
    if not url or "news.google.com" in url:
        return ""
    try:
        raw = _get(url, timeout=12).decode("utf-8", "ignore")
    except Exception:
        return ""
    paras = [_strip_tags(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", raw, flags=re.S | re.I)]
    text = " ".join(p for p in paras if len(p) > 15)
    return text[:limit]


# ════════════════════════════════════════════════════════════════
# 3. Ollama 判讀
# ════════════════════════════════════════════════════════════════
SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "kind": {"type": "string", "enum": ["policy", "project", "event", "none"]},
        "confidence": {"type": "number"},
        "name": {"type": "string"},
        "match": {"type": "string"},
        "level": {"type": "string", "enum": ["中央", "地方"]},
        "issuer": {"type": "string"},
        "category": {"type": "string"},
        "project_type": {"type": "string"},
        "county": {"type": "string"},
        "towns": {"type": "array", "items": {"type": "string"}},
        "date": {"type": "string"},
        "date_type": {"type": "string", "enum": ["生效", "宣布", "核定", "動工", "完工", "通車", "量產", "發生", "預計"]},
        "milestone": {"type": "string"},
        "happened": {"type": "boolean"},
        "direction": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["relevant", "kind", "confidence", "name", "county", "towns", "date", "date_type",
                 "milestone", "happened", "direction", "summary"],
}

SYSTEM = f"""你是台灣房地產資料整理助理。讀一則新聞，判斷它是否記錄了「會影響房價走勢的具體事件」，並輸出 JSON。

只有下列三種算 relevant=true：
- policy 政策：中央或地方政府「已決定或已實施」的房市相關政策，例如央行信用管制/利率、房屋稅與囤房稅、房地合一、青安等購屋補貼、平均地權條例、社宅與租金補貼、都更危老獎勵、災後重建方案。
- project 建設：有明確進度節點的重大建設，只限捷運、高鐵、鐵路、道路橋梁交流道、科學園區或大廠設廠、重劃區、社會住宅、都市更新；
  進度節點必須是具體動作：核定、決標、動工、完工、通車、量產、設廠、招租等。
- event 事件：地震等重大事件。
不算的（relevant=false, kind=none）：
- 房仲或建商的行情評論、個別建案廣告、統計數字、「進度曝光」「穩步推進」「爭取」「研議」「可望」這類沒有具體動作的報導
- 運動中心、美術館、圖書館、警察局或公所廳舍、污水下水道等一般公共設施
- 新聞只是順帶提到「過去已經實施的政策」（例如文中提到新青安、囤房稅），而不是這則新聞本身宣布新的決定或新的生效
- 跟台灣無關的
所有文字一律使用繁體中文。

欄位規則：
- name：政策用正式短名（如「第七波選擇性信用管制」「囤房稅2.0」）；建設用建設本身的名稱，不含進度（如「台中捷運藍線」，不要寫「台中捷運藍線動工」）。
- match：若這則新聞講的就是「既有清單」中的某一項，填那一項的名稱，否則填空字串。
- level / issuer：政策才需要，中央或地方，發布機關（如中央銀行、財政部、台北市政府）。
- category：政策用 {POLICY_CATS} 其中之一；project_type：建設用 {PROJECT_TYPES} 其中之一。
- match：只有在新聞講的確實是同一項建設時才填；例如新聞講社宅招租，就不能填成某條捷運。
- county：受影響的縣市（用「台」不用「臺」，例如台北市）；中央的政策一律填空字串。
- towns：受影響的鄉鎮市區名稱（如「西屯區」「竹北市」），不確定就給空陣列，不要亂猜。
- date：這個節點發生（或預計發生）的日期，格式 YYYY-MM-DD，只知道月份就 YYYY-MM，只知道年就 YYYY；新聞沒寫就用新聞日期。
- date_type：這個日期是什麼；milestone：這個節點的短描述（如「高架段土建動工」「第2戶成數上限調為7成」）。
- happened：節點已經發生 true；只是預計 false。
- direction：政策用 {POLICY_DIR} 之一（對房價是抑制、支撐或中性）；建設/事件用 {PROJECT_DIR} 之一。
- summary：40 字內的重點。
- confidence：0~1，你對整筆判讀的把握。"""


class Ollama:
    def __init__(self, model: str, url: str = OLLAMA_URL):
        self.model, self.url = model, url.rstrip("/")

    def check(self):
        try:
            tags = json.loads(urllib.request.urlopen(self.url + "/api/tags", timeout=5).read())
        except Exception:
            raise SystemExit(
                f"  ✗ 連不到 Ollama（{self.url}）。\n"
                "    1. 到 https://ollama.com/download 安裝並開啟 Ollama\n"
                f"    2. 在終端機執行：ollama pull {self.model}\n"
                "    3. 再執行一次")
        names = {m.get("name", "") for m in tags.get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise SystemExit(f"  ✗ Ollama 裡沒有模型 {self.model}，請先執行：ollama pull {self.model}\n"
                             f"    （目前已有：{', '.join(sorted(names)) or '無'}）")

    def ask(self, user: str) -> dict:
        body = json.dumps({
            "model": self.model, "stream": False, "format": SCHEMA,
            "options": {"temperature": 0, "num_ctx": 4096},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
        }).encode()
        req = urllib.request.Request(self.url + "/api/chat", data=body, headers={"Content-Type": "application/json"})
        for attempt in range(2):
            try:
                resp = json.loads(urllib.request.urlopen(req, timeout=300).read())
                return json.loads(resp["message"]["content"])
            except (json.JSONDecodeError, KeyError):
                if attempt:
                    return {"relevant": False, "kind": "none", "confidence": 0}
            except Exception as e:
                if attempt:
                    raise SystemExit(f"  ✗ Ollama 回應失敗：{e}")
                time.sleep(2)
        return {"relevant": False, "kind": "none", "confidence": 0}


def make_prompt(item: dict, article: str, known: List[str]) -> str:
    kind = "政府官方新聞稿／公告（日期與內容可信度高）" if item.get("origin") == "官方" else "新聞報導"
    parts = [f"來源類型：{kind}", f"發布日期：{item['date'] or '未知'}", f"來源：{item['source']}",
             f"標題：{item['title']}"]
    if item["snippet"]:
        parts.append(f"摘要：{item['snippet']}")
    if article:
        parts.append(f"內文節錄：{article}")
    if item.get("hint_county"):
        parts.append(f"（這則是用「{item['hint_county']}」搜尋到的，但以新聞內容為準）")
    parts.append("既有清單：" + ("、".join(known) if known else "（無）"))
    return "\n".join(parts)


# ════════════════════════════════════════════════════════════════
# 4. 合併進 events.csv
# ════════════════════════════════════════════════════════════════
_CN_NUM = str.maketrans("〇一二兩三四五六七八九", "01223456789")
_cc = None


def _t2(s: str) -> str:
    """簡體轉繁體（模型偶爾會輸出簡體字），沒有 opencc 套件就原樣回傳"""
    global _cc
    if not s:
        return s or ""
    if _cc is None:
        try:
            from opencc import OpenCC  # type: ignore
            _cc = OpenCC("s2tw")                    # 台灣用字（s2t 會把「核定」轉成「覈定」）
        except ImportError:
            _cc = False
    return price.norm_text(_cc.convert(s)) if _cc else price.norm_text(s)


def ensure_opencc():
    try:
        import opencc  # noqa: F401
    except ImportError:
        print("  第一次執行：安裝簡繁轉換套件 opencc …")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "opencc-python-reimplemented"])
        except Exception:
            print("  ⚠ 安裝失敗，略過簡繁轉換")


def _ms_class(label: str) -> Optional[str]:
    label = _t2(label)
    for cls, words in MILESTONE_CLASSES.items():
        if any(w in label for w in words):
            return cls
    return None


def _infer_type(text: str) -> str:
    text = _t2(text)
    for t, words in TYPE_RULES:
        if any(re.search(w, text) for w in words):
            return t
    return ""


def _ptype(t: str, name: str = "") -> str:
    """模型給的類型 → 標準類型；給「其他」或不認得時，從名稱推斷"""
    t = _t2(t)
    t = t if t in PROJECT_TYPES else TYPE_ALIASES.get(t, "")
    return t or _infer_type(name)


def _project_problem(name: str, label: str, ptype: str) -> Optional[str]:
    """回傳不收的原因；沒問題回傳 None"""
    if ptype == "社宅" or _infer_type(name) == "社宅" or _infer_type(label) == "社宅":
        return "社宅不收"                                 # 社宅興建／招租不算推升房價的建設
    if any(w in name for w in PUBLIC_WORDS) and not _infer_type(name) == "都更":
        return "一般公共設施"
    if not _ms_class(label) or any(w in label for w in VAGUE_WORDS):
        return "里程碑不明確"
    hint = _infer_type(label)                            # 里程碑講的是別種建設（例如捷運底下出現「社宅招租」）
    if hint and ptype and hint != ptype and hint in ("社宅", "都更"):
        return "里程碑跟建設類型不符"
    if any(w in label for w in PUBLIC_WORDS):
        return "里程碑跟建設類型不符"
    return None


def _norm_name(s: str) -> str:
    s = _t2(s).translate(_CN_NUM)
    for w in ("建設計畫", "計畫", "工程", "（", "）", "(", ")", "「", "」"):
        s = s.replace(w, "")
    return s


def _numbers(s: str) -> set:
    return set(re.findall(r"\d+", s.translate(_CN_NUM)))


_POLICY_STOP = ["上路", "實施", "正式", "新制", "政策", "方案", "措施", "宣布", "啟動", "推出", "鬆綁", "央行", "中央銀行"]


def _policy_key(s: str) -> str:
    s = _norm_name(s)
    for w in _POLICY_STOP:
        s = s.replace(w, "")
    return s[1:] if s.startswith("新") and len(s) > 3 else s


def _psim(a: str, b: str) -> float:
    return max(_sim(a, b), _sim(_policy_key(a), _policy_key(b)))


def _sim(a: str, b: str) -> float:
    """名稱相似度 0~1；數字（含中文數字）對不上的直接打折，避免「第七波」被當成「第一波」"""
    a, b = _norm_name(a), _norm_name(b)
    if not a or not b:
        return 0.0
    na, nb = _numbers(a), _numbers(b)
    penalty = 0.3 if na and nb and not (na <= nb or nb <= na) else 1.0
    if a in b or b in a:
        return 0.9 * penalty
    return difflib.SequenceMatcher(None, a, b).ratio() * penalty


def _norm_date(s: str, fallback: Optional[date]) -> str:
    s = (s or "").strip().replace("/", "-").replace(".", "-")
    m = re.match(r"^(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", s)
    if m and 1990 <= int(m.group(1)) <= 2060:
        y, mo, d = m.groups()
        if mo and 1 <= int(mo) <= 12:
            if d and 1 <= int(d) <= 31:
                return f"{y}-{int(mo):02d}-{int(d):02d}"
            return f"{y}-{int(mo):02d}"
        return y
    return fallback.isoformat() if fallback else ""


def _date_val(s: str) -> date:
    p = [int(x) for x in s.split("-")] + [1, 1]
    try:
        return date(p[0], p[1] or 1, p[2] or 1)
    except (ValueError, IndexError):
        return date(1900, 1, 1)


class Store:
    """events.csv 的讀寫與合併"""

    def __init__(self, path: Path = EVENTS_CSV):
        self.path = path
        self.codes = price.load_town_codes()
        self.county_code = {c: v["county_code"] for (c, _), v in self.codes.items()}
        self.changes: List[str] = []
        if path.exists():
            self.data = read_events_csv(path, self)
        elif OLD_JSON.exists():                                  # 舊版 events.json → 轉成 CSV
            self.data = json.loads(OLD_JSON.read_text(encoding="utf-8"))
            print(f"  （第一次使用 CSV 格式：從 {OLD_JSON.name} 轉換，存檔後會刪掉舊檔）")
        else:
            self.data = {}
        for k in ("policies", "projects", "events"):
            self.data.setdefault(k, [])

    # ── 名稱清單（給模型比對用） ──
    def known_names(self, county: Optional[str]) -> List[str]:
        names = [p["title"] for p in self.data["policies"] if not p.get("county") or p.get("county") == county]
        names += [p["name"] for p in self.data["projects"]
                  if not county or any(a["county"] == county for a in p.get("areas", []))]
        return names[-60:]

    # ── 區名檢查 ──
    def areas(self, county: str, towns: List[str]) -> List[dict]:
        out = []
        for t in towns or []:
            t = price.norm_text(t)
            if (county, t) in self.codes:
                out.append({"county": county, "town": t, "county_code": self.county_code[county],
                            "town_code": self.codes[(county, t)]["town_code"]})
        if not out and county in self.county_code:          # 不知道哪一區 → 整個縣市
            out.append({"county": county, "town": county if county in ("新竹市", "嘉義市") else "",
                        "county_code": self.county_code[county], "town_code": ""})
        return out

    def _new_id(self, prefix: str, group: str) -> str:
        # 取目前最大的號碼 +1（不能用「筆數 +1」：人工保留的編號可能比筆數大，會撞號）
        used = set()
        for g in ("policies", "projects", "events"):
            for x in self.data.get(g, []):
                m = re.match(re.escape(prefix) + r"(\d+)$", x.get("id", ""))
                if m:
                    used.add(int(m.group(1)))
        n = max(used, default=0) + 1
        return f"{prefix}{n:03d}"

    # ── 合併一筆判讀結果 ──
    def merge(self, r: dict, item: dict) -> str:
        county = price.norm_text(r.get("county", ""))
        if county and county not in self.county_code:
            county = ""
        src = item["url"]
        d = _norm_date(r.get("date", ""), item["date"])
        if not d:
            return "skip:無日期"
        kind, origin = r["kind"], item.get("origin", "新聞")
        for k in ("name", "match", "milestone", "summary", "issuer"):
            if r.get(k):
                r[k] = _t2(r[k])
        r["towns"] = [_t2(t) for t in r.get("towns") or []]
        if kind == "policy":
            if len(_norm_name(r.get("name", ""))) < 4:
                return "skip:政策名稱太短"
            if r.get("category") not in POLICY_CATS or r.get("category") == "其他":
                name = _t2(r.get("name", ""))
                r["category"] = next((c for c, ws in POLICY_CAT_RULES if any(w in name for w in ws)), "其他")
            if r.get("level") == "中央":
                county = ""
            return self._merge_policy(r, county, d, src, origin)
        if kind == "project":
            if not county:
                return "skip:建設沒有縣市"
            r["project_type"] = _ptype(r.get("project_type", ""), r.get("name", "") + r.get("milestone", ""))
            if not r["project_type"]:
                return "skip:不是房市相關建設"
            why = _project_problem(r.get("name", ""), r.get("milestone", ""), r["project_type"])
            if why:
                return "skip:" + why
            if not r.get("happened") and _date_val(d) < date.today() - timedelta(days=30):
                return "skip:預計日期已過"
            return self._merge_project(r, county, d, src, origin)
        if kind == "event":
            return self._merge_event(r, county, d, src, origin)
        return "skip"

    def _add_source(self, obj: dict, src: str, official: bool = False):
        srcs = obj.setdefault("sources", [obj["source"]] if obj.get("source") else [])
        if src and src not in srcs:
            if official:
                srcs.insert(0, src)                 # 官方來源排第一個
            else:
                srcs.append(src)

    def _upgrade(self, obj: dict, d: str, src: str, label: str, date_key: str = "date") -> bool:
        """既有資料只來自新聞，現在官方也發布了 → 改用官方日期"""
        if obj.get("origin") != "新聞":
            return False
        old = obj.get(date_key)
        obj[date_key], obj["origin"] = d, "官方"
        obj["source"] = src
        if old != d:
            self.changes.append(f"↑官方 {obj['id']} {label}：日期 {old} → {d}")
        return True

    def _merge_policy(self, r, county, d, src, origin="新聞"):
        title = r.get("name") or r.get("milestone")
        best, best_score = None, 0.0
        for p in self.data["policies"]:
            pc = p.get("county") or ""
            if pc and pc != county:                                     # 全國政策跟任何縣市都可以比
                continue
            strong = max(_psim(p["title"], title), _psim(p["title"], r["match"]) if r.get("match") else 0.0)
            if strong >= 0.85 and (not pc or pc == county):            # 名稱幾乎一樣 → 同一政策，不看日期
                if strong + 0.5 > best_score:
                    best, best_score = p, strong + 0.5
                continue
            if pc != county:
                continue
            days = abs((_date_val(p["date"]) - _date_val(d)).days)
            close = days <= 20
            s = max(_psim(p["title"], title), _psim(p["title"], r["match"]) if r.get("match") else 0.0)
            cat = r.get("category")
            if days <= 7 and cat and cat != "其他" and cat == p.get("category"):   # 同類政策、一週內 → 同一次
                s = max(s, 0.8)
            if s >= 0.75 or (close and s >= 0.5):
                s += 0.2 if close else 0.0
                if s > best_score:
                    best, best_score = p, s
        if best:
            self._add_source(best, src, origin == "官方")
            if origin == "官方" and self._upgrade(best, d, src, best["title"]):
                return f"upd:{best['id']}"
            return f"dup:{best['id']}"
        pid = self._new_id("A-P", "policies")
        self.data["policies"].append({
            "id": pid, "level": r.get("level") or ("地方" if county else "中央"), "issuer": r.get("issuer", ""),
            "county": county or None, "county_code": self.county_code.get(county) if county else None,
            "title": title, "category": r.get("category") if r.get("category") in POLICY_CATS else "其他",
            "date": d, "date_type": r.get("date_type", "宣布"),
            "direction": r["direction"] if r.get("direction") in POLICY_DIR else "中性",
            "summary": r.get("summary", ""), "source": src, "sources": [src], "auto": True, "origin": origin,
            "confidence": round(float(r.get("confidence", 0)), 2)})
        self.changes.append(f"＋政策（{origin}）{pid} {d} {county or '全國'}｜{title}")
        return f"new:{pid}"

    @staticmethod
    def _name_score(a: str, b: str) -> float:
        """建設名稱相似度：除了一般相似度，也看短名稱的字是不是都出現在長名稱裡（「屏東高鐵」vs「高鐵延伸屏東」）"""
        s = _sim(a, b)
        na, nb = _norm_name(a), _norm_name(b)
        for pat in (r"([紅橘橙黃綠藍紫棕白青])線", r"([東西南北])環", r"([東西南北])延"):   # 黃線≠紅線、北環≠南環
            ka, kb = set(re.findall(pat, na)), set(re.findall(pat, nb))
            if ka and kb and not ka & kb:
                return 0.2
        x, y = sorted((na, nb), key=len)
        if len(x) >= 4 and all(ch in y for ch in x):    # 要「全部」字都出現，避免黃線/紅線這種只差一字的被併在一起
            s = max(s, 0.9)
        return s

    def _find_project(self, r, county):
        best, score = None, 0.0
        rt = r.get("project_type", "")
        for p in self.data["projects"]:
            if not any(a["county"] == county for a in p.get("areas", [])):
                continue
            pt = _ptype(p.get("type", ""), p["name"])
            if rt and pt and rt != pt and {rt, pt} not in ({"產業", "重劃區"}, {"鐵路", "高鐵"}):   # 類型不同不合併
                continue
            s = max(self._name_score(p["name"], r.get("name", "")),
                    self._name_score(p["name"], r.get("match", "")) if r.get("match") else 0)
            if s > score:
                best, score = p, s
        return best if score >= 0.6 else None

    def _merge_project(self, r, county, d, src, origin="新聞"):
        label = r.get("milestone") or r.get("date_type") or "進度"
        status = "已完成" if r.get("happened") else "預計"
        p = self._find_project(r, county)
        if p is None:                    # 名稱對不上，但同縣市某項建設 30 天內有同類、內容相近的節點 → 同一件事
            cls, text = _ms_class(label), r.get("name", "") + label
            for q in self.data["projects"]:
                if not any(a["county"] == county for a in q.get("areas", [])):
                    continue
                for m in q["milestones"]:
                    if (_ms_class(m["label"]) == cls and abs((_date_val(m["date"]) - _date_val(d)).days) <= 30
                            and max(_sim(m["label"], text), self._name_score(m["label"], r.get("name", ""))) >= 0.5):
                        self._add_source(q, src, origin == "官方")
                        return f"dup:{q['id']}"
        if p is None:                    # 名稱跟別的縣市的建設幾乎一樣 → 多半是縣市判斷錯了
            for q in self.data["projects"]:
                if _sim(q["name"], r.get("name", "")) >= 0.85 and not any(a["county"] == county for a in q.get("areas", [])):
                    return "skip:縣市可能有誤"
        if p:
            self._add_source(p, src, origin == "官方")
            cls = _ms_class(label)
            for m in p["milestones"]:
                near = abs((_date_val(m["date"]) - _date_val(d)).days) <= 30
                mc = _ms_class(m["label"])
                same = (mc == cls) if (mc and cls) else _sim(m["label"], label) >= 0.5
                if same and m["status"] == "已完成" and status == "預計" and cls in ("規劃", "發包"):
                    return f"dup:{p['id']}"          # 已經核定／決標過了，新聞說「預計核定」是在回顧
                if same and (near or m["status"] == "預計" and status == "預計"
                                                                 or m["status"] == "預計" and status == "已完成"):
                    if m["status"] == "預計" and status == "已完成":      # 預計的事情真的發生了 → 更新
                        m.update(date=d, label=label, status="已完成")
                        self.changes.append(f"✓建設 {p['id']} {p['name']}：{d} {label}（預計→已完成）")
                        return f"upd:{p['id']}"
                    if origin == "官方" and p.get("origin") == "新聞" and m["date"] != d and m["status"] == status:
                        self.changes.append(f"↑官方 {p['id']} {p['name']}「{m['label']}」：日期 {m['date']} → {d}")
                        m["date"] = d
                        return f"upd:{p['id']}"
                    return f"dup:{p['id']}"
            p["milestones"].append({"date": d, "label": label, "status": status, "origin": origin})
            p["milestones"].sort(key=lambda m: _date_val(m["date"]))
            self.changes.append(f"＋里程碑 {p['id']} {p['name']}：{d} {label}（{status}）")
            return f"ms:{p['id']}"
        pid = self._new_id("A-J", "projects")
        self.data["projects"].append({
            "id": pid, "name": r.get("name") or label,
            "type": r["project_type"],
            "direction": r["direction"] if r.get("direction") in PROJECT_DIR else "利多",
            "areas": self.areas(county, r.get("towns", [])),
            "milestones": [{"date": d, "label": label, "status": status, "origin": origin}],
            "summary": r.get("summary", ""), "source": src, "sources": [src], "auto": True, "origin": origin,
            "confidence": round(float(r.get("confidence", 0)), 2)})
        self.changes.append(f"＋建設（{origin}）{pid} {county}｜{r.get('name')}：{d} {label}")
        return f"new:{pid}"

    def _merge_event(self, r, county, d, src, origin="新聞"):
        title = r.get("name") or r.get("milestone")
        for e in self.data["events"]:
            if _sim(e["title"], title) >= 0.6 and abs((_date_val(e["date"]) - _date_val(d)).days) <= 10:
                self._add_source(e, src, origin == "官方")
                if origin == "官方" and self._upgrade(e, d, src, e["title"]):
                    return f"upd:{e['id']}"
                return f"dup:{e['id']}"
        eid = self._new_id("A-E", "events")
        self.data["events"].append({
            "id": eid, "title": title, "date": d,
            "direction": r["direction"] if r.get("direction") in PROJECT_DIR else "利空",
            "areas": self.areas(county, r.get("towns", [])) if county else [],
            "summary": r.get("summary", ""), "source": src, "sources": [src], "auto": True, "origin": origin,
            "confidence": round(float(r.get("confidence", 0)), 2)})
        self.changes.append(f"＋事件（{origin}）{eid} {d} {county}｜{title}")
        return f"new:{eid}"

    def save(self):
        self.data["policies"].sort(key=lambda p: _date_val(p["date"]))
        self.data["events"].sort(key=lambda e: _date_val(e["date"]))
        tmp = self.path.with_suffix(".tmp")
        write_events_csv(self.data, tmp)
        for attempt in range(10):
            try:
                os.replace(tmp, self.path)
                break
            except PermissionError:
                if attempt == 0:
                    print(f"\n  ⚠ {self.path.name} 被其他程式（多半是 Excel）開著，請關掉它，程式會自動重試 …")
                time.sleep(6)
        else:
            raise SystemExit(f"  ✗ 無法寫入 {self.path}，判讀結果暫存在 {tmp.name}，關掉 Excel 後把它改名成 {self.path.name} 即可。")
        for old in (OLD_JSON, OLD_DOC_CSV):
            try:
                old.unlink()
            except OSError:
                pass


CSV_FIELDS = ["編號", "類型", "名稱", "節點", "日期", "狀態", "日期性質", "層級", "發布單位", "分類",
              "縣市", "行政區", "方向", "說明", "來源方式", "信心度", "來源"]


def _areas_text(areas: List[dict]) -> Tuple[str, str]:
    counties = list(dict.fromkeys(a["county"] for a in areas))
    if len(counties) == 1:
        towns = [a["town"] for a in areas if a["town"] and a["town"] != a["county"]]
    else:
        towns = [a["county"] + (a["town"] if a["town"] != a["county"] else "") for a in areas]
    return "、".join(counties), "、".join(towns)


def _origin(obj: dict) -> str:
    return obj.get("origin") or ("新聞" if obj.get("auto") else "人工")


def _src_text(obj: dict) -> str:
    return " ".join(obj.get("sources") or ([obj["source"]] if obj.get("source") else []))


def write_events_csv(data: dict, path: Path):
    rows = []
    for p in data["policies"]:
        rows.append({"編號": p["id"], "類型": "政策", "名稱": p["title"], "日期": p["date"],
                     "日期性質": p.get("date_type", ""), "層級": p.get("level", ""), "發布單位": p.get("issuer", ""),
                     "分類": p.get("category", ""), "縣市": p.get("county") or "全國", "方向": p.get("direction", ""),
                     "說明": p.get("summary", ""), "來源方式": _origin(p),
                     "信心度": p.get("confidence", ""), "來源": _src_text(p)})
    for p in data["projects"]:
        counties, towns = _areas_text(p.get("areas", []))
        base = {"編號": p["id"], "類型": "建設", "名稱": p["name"], "分類": p.get("type", ""), "縣市": counties,
                "行政區": towns, "方向": p.get("direction", ""), "說明": p.get("summary", ""),
                "來源方式": _origin(p), "信心度": p.get("confidence", ""), "來源": _src_text(p)}
        for m in p["milestones"] or [{"date": "", "label": "", "status": ""}]:
            rows.append(dict(base, 節點=m["label"], 日期=m["date"], 狀態=m["status"],
                             來源方式=m.get("origin") or _origin(p)))
    for e in data["events"]:
        counties, towns = _areas_text(e.get("areas", []))
        rows.append({"編號": e["id"], "類型": "事件", "名稱": e["title"], "日期": e["date"], "狀態": "已完成",
                     "日期性質": "發生", "縣市": counties, "行政區": towns, "方向": e.get("direction", ""),
                     "說明": e.get("summary", ""), "來源方式": _origin(e),
                     "信心度": e.get("confidence", ""), "來源": _src_text(e)})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)


def _parse_areas(counties_text: str, towns_text: str, store: "Store") -> List[dict]:
    counties = [price.norm_text(c) for c in re.split(r"[、,，]", counties_text or "") if c.strip()]
    counties = [c for c in counties if c in store.county_code]
    areas = []
    for tok in [price.norm_text(t) for t in re.split(r"[、,，]", towns_text or "") if t.strip()]:
        county = next((c for c in store.county_code if tok.startswith(c)), None)
        town = tok[len(county):] if county else tok
        if county is None:
            county = next((c for c in counties if (c, town) in store.codes), counties[0] if counties else "")
        areas += store.areas(county, [town] if town else [])
    for c in counties:                         # 有寫縣市但沒寫區 → 整個縣市
        if not any(a["county"] == c for a in areas):
            areas += store.areas(c, [])
    seen, out = set(), []
    for a in areas:
        k = (a["county"], a["town"])
        if k not in seen:
            seen.add(k)
            out.append(a)
    return out


def _conf(v) -> Optional[float]:
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def _decode_csv(raw: bytes) -> str:
    """UTF-8（含 Excel 的「CSV UTF-8」）、Big5（Excel 存成一般 CSV）都讀得懂"""
    for enc in ("utf-8-sig", "cp950", "utf-16"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if "編號" in text[:300]:
            return text
    raise SystemExit("  ✗ 讀不懂 events.csv 的編碼，請在 Excel 用「另存新檔 → CSV UTF-8」存一次。")


def read_events_csv(path: Path, store: "Store") -> dict:
    text = _decode_csv(path.read_bytes())
    data = {"policies": [], "projects": [], "events": []}
    projects: Dict[str, dict] = {}
    for r in csv.DictReader(io.StringIO(text)):
        r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
        if not r.get("編號"):
            continue
        kind, sources = r.get("類型"), r.get("來源", "").split()
        origin = {"自動": "新聞", "": "人工"}.get(r.get("來源方式", ""), r.get("來源方式"))
        common = {"id": r["編號"], "direction": r.get("方向", ""), "summary": r.get("說明", ""),
                  "auto": origin != "人工", "origin": origin, "confidence": _conf(r.get("信心度")),
                  "source": sources[0] if sources else "", "sources": sources}
        if kind == "政策":
            county = price.norm_text(r.get("縣市", ""))
            county = county if county in store.county_code else None
            data["policies"].append(dict(common, title=r.get("名稱", ""), level=r.get("層級", ""),
                                         issuer=r.get("發布單位", ""), category=r.get("分類", ""), county=county,
                                         county_code=store.county_code.get(county) if county else None,
                                         date=_norm_date(r.get("日期", ""), None), date_type=r.get("日期性質", "")))
        elif kind == "建設":
            p = projects.get(r["編號"])
            if p is None:
                p = projects[r["編號"]] = dict(common, name=r.get("名稱", ""), type=r.get("分類", ""),
                                              areas=_parse_areas(r.get("縣市", ""), r.get("行政區", ""), store),
                                              milestones=[])
                data["projects"].append(p)
            else:
                for u in sources:
                    if u not in p["sources"]:
                        p["sources"].append(u)
            if origin == "人工" and p["origin"] != "人工":              # 有任何一列是人工 → 整項是人工整理的
                p["origin"], p["auto"] = "人工", False
            if r.get("日期") or r.get("節點"):
                p["milestones"].append({"date": _norm_date(r.get("日期", ""), None), "label": r.get("節點", ""),
                                        "status": r.get("狀態") or "預計", "origin": origin})
        elif kind == "事件":
            data["events"].append(dict(common, title=r.get("名稱", ""), date=_norm_date(r.get("日期", ""), None),
                                       areas=_parse_areas(r.get("縣市", ""), r.get("行政區", ""), store)))
    for p in data["projects"]:
        p["milestones"].sort(key=lambda m: _date_val(m["date"]))
    return data


# ════════════════════════════════════════════════════════════════
# 5. 主程式
# ════════════════════════════════════════════════════════════════
def _load_seen() -> dict:
    try:
        return json.loads(SEEN_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _hash(item) -> str:
    return hashlib.md5(_title_key(item["title"]).encode()).hexdigest()[:16]


def _save_all(store: "Store", seen: dict, review: list):
    store.save()
    SEEN_JSON.parent.mkdir(parents=True, exist_ok=True)
    SEEN_JSON.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    if review:
        new_file = not REVIEW_CSV.exists()
        with REVIEW_CSV.open("a", encoding="utf-8-sig" if new_file else "utf-8", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["新聞日期", "標題", "類型", "名稱", "縣市", "節點日期", "節點", "信心度", "連結"])
            w.writerows(review)
        review.clear()


def run(days: Optional[int] = None, model: str = DEFAULT_MODEL, limit: Optional[int] = None,
        dry_run: bool = False, backfill: bool = False, from_year: int = BACKFILL_FROM, llm=None):
    t0 = time.time()
    seen = _load_seen()
    ensure_opencc()
    if llm is None:
        llm = Ollama(model)
        llm.check()

    official = fetch_official()
    if backfill:
        items = official + fetch_backfill(from_year)
        span = f"{from_year} 年至今"
    else:
        if days is None:
            days = DEFAULT_DAYS if seen else FIRST_RUN_DAYS
        since = date.today() - timedelta(days=days)
        items = [x for x in official if x["date"] is None or x["date"] >= since or x["engine"] == "gov"]
        items += fetch_all(since)
        span = f"近 {days} 天"
    cand = [x for x in prefilter(items) if _hash(x) not in seen]
    # 官方先判讀（建立正確日期），新聞後判讀（重複的只補來源）
    cand.sort(key=lambda x: (x.get("origin") == "官方", x["date"] or date.min), reverse=True)
    if limit:
        cand = cand[:limit]
    print(f"② 粗篩：{len(items)} 則 → 標題相關且沒看過的 {len(cand)} 則（{span}）")
    if not cand:
        print("  沒有新的新聞，結束。")
        return

    store = Store()
    review, stat = [], {"new": 0, "dup": 0, "ms": 0, "upd": 0, "none": 0, "low": 0, "skip": 0}
    print(f"③ 用 Ollama（{getattr(llm, 'model', 'test')}）判讀 …"
          + ("" if dry_run else f"（每 {CHECKPOINT_EVERY} 則存檔一次，可以隨時 Ctrl+C 中斷）"))
    done, t_llm = 0, time.time()
    try:
        for i, item in enumerate(cand, 1):
            need_text = item["engine"] in ("bing", "gov") or (item["engine"] == "official" and len(item["snippet"]) < 200)
            article = fetch_article_text(item["url"]) if need_text else ""
            r = llm.ask(make_prompt(item, article, store.known_names(item.get("hint_county"))))
            conf = float(r.get("confidence") or 0)
            if not r.get("relevant") or r.get("kind") not in ("policy", "project", "event"):
                stat["none"] += 1
                res = "none"
            elif conf < MIN_CONFIDENCE:
                stat["low"] += 1
                review.append([item["date"] or "", item["title"], r.get("kind"), r.get("name"), r.get("county"),
                               r.get("date"), r.get("milestone"), conf, item["url"]])
                res = "low"
            else:
                res = store.merge(r, item)
                stat[res.split(":")[0]] = stat.get(res.split(":")[0], 0) + 1
            seen[_hash(item)] = {"t": item["title"], "d": str(item["date"] or ""), "r": res}
            done = i
            eta = (time.time() - t_llm) / i * (len(cand) - i) / 60
            print(f"\r  {i}/{len(cand)}　新增 {stat['new']}、里程碑 {stat['ms']}、更新 {stat['upd']}、重複 {stat['dup']}、"
                  f"無關 {stat['none']}、待確認 {stat['low']}　剩約 {eta:.0f} 分", end="", flush=True)
            if not dry_run and i % CHECKPOINT_EVERY == 0:
                _save_all(store, seen, review)
    except KeyboardInterrupt:
        print(f"\n  已中斷：判讀了 {done}/{len(cand)} 則，" + ("（--dry-run 不存檔）" if dry_run else "已存檔，下次會接著做。"))
        if not dry_run:
            _save_all(store, seen, review)
        return
    print()

    print("④ 變更：" + ("無" if not store.changes else ""))
    for c in store.changes:
        print("  " + c)
    if dry_run:
        print("（--dry-run：沒有寫入檔案）")
        return
    _save_all(store, seen, review)
    print(f"⑤ 已更新 {EVENTS_CSV.relative_to(ROOT)}"
          + (f"；{stat['low']} 則信心不足 → {REVIEW_CSV.relative_to(ROOT)}" if stat["low"] else ""))
    print(f"完成，用時 {(time.time() - t0) / 60:.1f} 分鐘。")


def recheck(dry_run: bool = False):
    """用目前的規則重新檢查「自動」加入的資料：人工的不動，自動的逐筆重新驗證、去重"""
    ensure_opencc()
    store = Store()
    data = store.data
    replay = []                         # (kind, r, item)
    keep_pol, keep_proj, keep_ev = [], [], []
    for p in data["policies"]:
        if p.get("origin", "人工") == "人工":
            keep_pol.append(p)
            continue
        replay.append(dict(kind="policy", name=p["title"], match="", level=p.get("level"), issuer=p.get("issuer", ""),
                           category=p.get("category", ""), county=p.get("county") or "", towns=[], date=p["date"],
                           date_type=p.get("date_type", ""), milestone="", happened=True, direction=p.get("direction"),
                           summary=p.get("summary", ""), confidence=p.get("confidence") or 1, _p=p))
    for p in data["projects"]:
        auto_ms = [m for m in p["milestones"] if (m.get("origin") or p.get("origin")) != "人工"]
        man_ms = [m for m in p["milestones"] if m not in auto_ms]
        counties = list(dict.fromkeys(a["county"] for a in p.get("areas", [])))
        towns = [a["town"] for a in p.get("areas", []) if a["town"] and a["town"] != a["county"]]
        for m in auto_ms:
            replay.append(dict(kind="project", name=p["name"], match="", project_type=p.get("type", ""),
                               county=counties[0] if counties else "", towns=towns, date=m["date"],
                               date_type="", milestone=m["label"], happened=m["status"] == "已完成",
                               direction=p.get("direction"), summary=p.get("summary", ""),
                               confidence=p.get("confidence") or 1, _p=p, _origin=m.get("origin") or p.get("origin")))
        if p.get("origin", "人工") == "人工":
            keep_proj.append(dict(p, milestones=man_ms))
    for e in data["events"]:
        if e.get("origin", "人工") == "人工":
            keep_ev.append(e)
        else:
            counties = list(dict.fromkeys(a["county"] for a in e.get("areas", [])))
            replay.append(dict(kind="event", name=e["title"], county=counties[0] if counties else "", towns=[],
                               date=e["date"], milestone="", happened=True, direction=e.get("direction"),
                               summary=e.get("summary", ""), confidence=e.get("confidence") or 1, _p=e))
    store.data = {"policies": keep_pol, "projects": keep_proj, "events": keep_ev}
    store.changes = []
    stat, examples = {}, {}
    for r in sorted(replay, key=lambda r: _date_val(r["date"])):
        src_obj = r.pop("_p")
        origin = r.pop("_origin", None) or src_obj.get("origin") or "新聞"
        srcs = src_obj.get("sources") or [src_obj.get("source", "")]
        res = store.merge(r, {"url": srcs[0] if srcs else "", "date": None, "origin": origin})
        key = res.split(":")[0] if not res.startswith("skip") else res
        stat[key] = stat.get(key, 0) + 1
        if res.startswith("skip"):
            examples.setdefault(res, []).append(f"{r.get('name', '')}｜{r.get('milestone', '')}")
        obj_id = res.split(":")[1] if ":" in res and not res.startswith("skip") else None
        if obj_id:
            for grp in ("policies", "projects", "events"):
                for o in store.data[grp]:
                    if o["id"] == obj_id:
                        for u in srcs[1:]:
                            store._add_source(o, u)
    n_before = len(replay)
    print(f"重新檢查 {n_before} 筆自動資料：")
    for k, v in sorted(stat.items(), key=lambda kv: -kv[1]):
        label = {"new": "保留為新項目", "ms": "併入既有建設（新里程碑）", "dup": "重複，刪除", "upd": "更新既有項目"}.get(k, k)
        print(f"  {label}：{v}")
        for ex in examples.get(k, [])[:6]:
            print(f"      例：{ex}")
    if dry_run:
        print("（--dry-run：沒有寫入檔案）")
        return
    store.save()
    print(f"已更新 {EVENTS_CSV.relative_to(ROOT)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="自動更新政策與建設節點（新聞 + Ollama）")
    ap.add_argument("--days", type=int, help=f"往回抓幾天（預設 {DEFAULT_DAYS}，第一次 {FIRST_RUN_DAYS}）")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Ollama 模型（預設 {DEFAULT_MODEL}）")
    ap.add_argument("--limit", type=int, help="最多判讀幾則（試跑用）")
    ap.add_argument("--dry-run", action="store_true", help="只顯示變更，不寫檔")
    ap.add_argument("--backfill", action="store_true", help="回補：逐年搜尋各縣市地方政策")
    ap.add_argument("--from-year", type=int, default=BACKFILL_FROM, help=f"回補從哪一年開始（預設 {BACKFILL_FROM}）")
    ap.add_argument("--recheck", action="store_true", help="用目前的規則重新檢查已自動加入的資料（不需要 Ollama）")
    a = ap.parse_args(argv)
    if a.recheck:
        recheck(dry_run=a.dry_run)
        return
    run(days=a.days, model=a.model, limit=a.limit, dry_run=a.dry_run, backfill=a.backfill, from_year=a.from_year)


if __name__ == "__main__":
    main()
