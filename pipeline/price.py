"""房價資料：下載實價登錄 → 整理 → 去除重複 → 輸出 CSV → 更新網站資料

執行方式
  - 最外層 run.py 按 ▶，選「2. 更新房價資料」
  - 或在終端機：python run.py price              最近 20 季（5 年）
               python run.py price --latest 8   最近 8 季
               python run.py price --seasons 114S1 114S2
               python run.py price --offline    不下載，只用 price_data/raw/ 裡的 zip
               python run.py price --no-site    不更新網站資料

輸出（price_data/output/，utf-8-sig，用 Excel 開中文不會亂碼）
  transactions.csv      每一筆成交（去重後）
  duplicates.csv        被判定為重複而刪掉的紀錄，附原因
  district_summary.csv  各區最近 12 個月每坪均價
  county_summary.csv    各縣市最近 12 個月每坪均價
  yearly_summary.csv    各區、各縣市每一年的每坪均價
  quarterly_summary.csv 各區、各縣市每一季的每坪中位數（網站走勢圖用，也寫進 data.json）
  presale_projects.csv  預售屋新建案：建案名稱、開賣時間、戶數、均價（網站「相關建案」用，也寫進 backend/data/presale.json）
並更新 backend/data/data.json（網站地圖依每坪均價上色）

資料來源：內政部不動產交易實價查詢服務網 https://plvr.land.moi.gov.tw/DownloadOpenData
授權：政府資料開放授權條款第 1 版（使用時要標示出處）

本檔分成幾段：
  1. 設定        路徑、縣市代碼、篩選規則（要調整改這裡）
  2. 小工具      文字正規化、民國日期、中文數字
  3. 實價登錄    下載與解析
  4. 去除重複
  5. 統計        各區均價、年增率、每年走勢、寫回網站
  6. 主程式
"""
import argparse
import concurrent.futures
import csv
import io
import json
import re
import ssl
import statistics
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple


# ════════════════════════════════════════════════════════════════
# 1. 設定
# ════════════════════════════════════════════════════════════════
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # 讓 config.py 找得到
import config  # noqa: E402  路徑都集中在專案根目錄的 config.py

ROOT = config.ROOT
RAW_DIR = config.RAW_DIR                                # 下載下來的原始 zip
OUTPUT_DIR = config.OUTPUT_DIR                          # 整理好的 CSV
BACKEND_DATA = config.PRICE_JSON                        # 網站後端讀的資料
BACKEND_PRESALE = config.PRESALE_JSON                   # 各區預售屋新建案（網站「相關建案」用）
TOWNS_TOPO = config.TOWNS_TOPO                          # 用來對照行政區代碼

SQM_PER_PING = 3.305785                                 # 1 坪 = 3.305785 平方公尺
MIN_QUARTER_SAMPLES = 3                                 # 一季少於幾筆就不畫在走勢圖上
DEFAULT_SEASONS = 20                                    # 預設抓幾季（20 季 = 5 年）
PARALLEL_DOWNLOADS = 3                                  # 同時下載幾季（網站限制整個 IP 的總頻寬，開更多不會比較快）

# 實價登錄檔名開頭的英文字母 → 縣市
COUNTY_BY_LETTER = {
    "A": "台北市", "B": "台中市", "C": "基隆市", "D": "台南市", "E": "高雄市",
    "F": "新北市", "G": "宜蘭縣", "H": "桃園市", "I": "嘉義市", "J": "新竹縣",
    "K": "苗栗縣", "M": "南投縣", "N": "彰化縣", "O": "新竹市", "P": "雲林縣",
    "Q": "嘉義縣", "T": "屏東縣", "U": "花蓮縣", "V": "台東縣", "W": "金門縣",
    "X": "澎湖縣", "Z": "連江縣",
}
# 要處理的檔案種類：A = 不動產買賣（成屋），B = 預售屋買賣
FILE_KINDS = {"A": "買賣", "B": "預售屋"}

# 備註出現這些字 → 特殊交易，不列入均價（例如親友間買賣價格不正常）
SPECIAL_KEYWORDS = [
    "親友", "員工", "二親等", "特殊關係", "瑕疵", "凶宅", "兇宅", "急買急賣", "債權債務",
    "法拍", "政府機關標讓售", "含增建", "毛胚", "毛坯", "受債權債務影響", "共有人", "畸零地",
    "地上權", "與關係人", "合建", "分次登記",
]
# 只有這些建物型態列入均價（排除店面、廠辦、工廠等）
RESIDENTIAL_TYPES = ["住宅大樓", "華廈", "公寓", "透天厝", "套房"]

SUMMARY_MONTHS = 12          # 均價用最近幾個月的成交
MIN_SAMPLES = 3              # 一區至少幾筆成交才給均價

# 去重：同一間房子的判定門檻
DUP_AREA_TOL_PING = 0.5      # 坪數差
DUP_PRICE_TOL = 0.03         # 總價差（比例）
DUP_DAYS_TOL = 365 * 3       # 日期差（預售屋簽約到交屋可能隔好幾年）
# 來源優先度：數字越小越優先（重複時保留這筆）
DUP_PRIORITY = {("lvr", "買賣"): 0, ("lvr", "預售屋"): 1}

# transactions.csv 的欄位（之後加其他網站，也要輸出這些欄位才能一起去重、統計）
RECORD_FIELDS = [
    "uid",                 # 來源內的唯一編號（實價登錄的「編號」）
    "source",              # 資料來源，lvr = 實價登錄
    "category",            # 買賣 / 預售屋
    "county", "town",      # 縣市、鄉鎮市區
    "town_code",           # 內政部行政區代碼（對得上地圖）
    "address",             # 地址（實價登錄為去識別化的區段門牌，例如「XX路1~30號」）
    "trade_date",          # 交易日期 YYYY-MM-DD
    "building_type",       # 建物型態
    "main_use",            # 主要用途
    "floor",               # 移轉層次（第幾樓）
    "total_floors",        # 總樓層數
    "area_ping",           # 建物移轉總坪數（含車位）
    "parking_area_ping",   # 車位坪數
    "house_area_ping",     # 扣掉車位的坪數
    "total_price",         # 總價（元，含車位）
    "parking_price",       # 車位總價（元）
    "house_price",         # 扣掉車位的總價（元）
    "unit_price_ping",     # 每坪單價（萬元/坪，扣車位後計算）
    "rooms", "halls", "baths",
    "build_date",          # 建築完成日期
    "age",                 # 屋齡（交易當時，年）
    "elevator",            # 有無電梯
    "note",                # 備註
    "special",             # 1 = 特殊交易，不列入均價
    "residential",         # 1 = 住宅類，列入均價
    "dup_key",             # 去重用的房屋指紋
    "project",             # 建案名稱（只有預售屋有）
]


# ════════════════════════════════════════════════════════════════
# 2. 小工具
# ════════════════════════════════════════════════════════════════
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}
COUNTY_PREFIX = re.compile("^(" + "|".join(COUNTY_BY_LETTER.values()) + ")")


def norm_text(s) -> str:
    """全形轉半形、臺→台、去掉空白"""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    return s.replace("臺", "台").replace(" ", "").replace("　", "").strip()


def cn_to_int(s: str) -> Optional[int]:
    """'十二' → 12、'二十一' → 21、'3' → 3；看不懂回傳 None"""
    s = norm_text(s)
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, cur = 0, 0
    for ch in s:
        if ch in CN_DIGITS:
            cur = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            total += (cur or 1) * CN_UNITS[ch]
            cur = 0
        else:
            return None
    return total + cur


def parse_floor(s: str) -> Optional[int]:
    """'十二層' → 12、'三層，四層' → 3（取第一個）、'全' / '地下一層' → None"""
    s = norm_text(s)
    if not s:
        return None
    first = re.split(r"[,，、]", s)[0]
    if "層" not in first:
        first += "層"
    m = re.match(r"^(.+?)層", first)
    if not m or first.startswith("地下"):
        return None
    return cn_to_int(m.group(1))


def roc_to_date(s) -> Optional[date]:
    """民國日期 '1130815' / '990105' / '11308' → date；日期不完整時日=1"""
    s = re.sub(r"\D", "", norm_text(s))
    if len(s) in (6, 7):
        y, m, d = int(s[:-4]), int(s[-4:-2]), int(s[-2:])
    elif len(s) in (4, 5):
        y, m, d = int(s[:-2]), int(s[-2:]), 1
    else:
        return None
    for day in (max(d, 1), 1):
        try:
            return date(y + 1911, m, day)
        except ValueError:
            continue
    return None


def to_float(s) -> float:
    try:
        return float(norm_text(s).replace(",", "")) if s not in (None, "") else 0.0
    except ValueError:
        return 0.0


def to_int(s) -> Optional[int]:
    try:
        return int(float(norm_text(s).replace(",", "")))
    except (ValueError, TypeError):
        return None


def norm_address(addr: str) -> str:
    """去重用的地址：去掉縣市前綴、括號註記，統一 之/~ 寫法"""
    a = norm_text(addr)
    a = re.sub(r"[（(].*?[）)]", "", a)
    a = COUNTY_PREFIX.sub("", a)
    return a.replace("之", "-").replace("~", "-").replace("～", "-")


def load_town_codes() -> Dict[tuple, dict]:
    """從地圖資料讀出 (縣市, 區) → 代碼"""
    text = TOWNS_TOPO.read_text(encoding="utf-8")
    topo = json.loads(text[text.index("{"): text.rindex("}") + 1])
    return {(norm_text(g["properties"]["COUNTYNAME"]), norm_text(g["properties"]["TOWNNAME"])):
            {"town_code": g["properties"]["TOWNCODE"], "county_code": g["properties"]["COUNTYCODE"]}
            for g in topo["objects"]["towns"]["geometries"]}


# ════════════════════════════════════════════════════════════════
# 3. 實價登錄：下載與解析
# ════════════════════════════════════════════════════════════════
SOURCE = "lvr"
SEASON_URL = "https://plvr.land.moi.gov.tw/DownloadSeason?season={season}&type=zip&fileName=lvr_landcsv.zip"
HEADERS = {"User-Agent": "Mozilla/5.0 (taiwan-house-map student project; open-data downloader)"}

# 不同年份的欄位名稱寫法不同，列出同一欄位可能的名字（比對時去掉 - 與括號）
COLUMN_ALIASES = {
    "town": ["鄉鎮市區"],
    "target": ["交易標的"],
    "address": ["土地位置建物門牌", "土地區段位置建物區段門牌", "土地區段位置或建物區門牌", "土地區段位置建物區門牌"],
    "date": ["交易年月日", "交易年月", "民國年月"],
    "floor": ["移轉層次"],
    "total_floors": ["總樓層數", "總層數"],
    "building_type": ["建物型態"],
    "main_use": ["主要用途"],
    "build_date": ["建築完成年月", "建築完成日期"],
    "area_sqm": ["建物移轉總面積平方公尺"],
    "rooms": ["建物現況格局房", "建物現況格局房數"],
    "halls": ["建物現況格局廳", "建物現況格局廳數"],
    "baths": ["建物現況格局衛", "建物現況格局衛浴數"],
    "total_price": ["總價元"],
    "parking_area_sqm": ["車位移轉總面積平方公尺"],
    "parking_price": ["車位總價元"],
    "note": ["備註"],
    "special_note": ["特殊交易備註"],
    "serial": ["編號"],
    "elevator": ["電梯"],
    "project": ["建案名稱"],
    "cancel": ["解約情形"],
}

_ssl_ctx = None


def ssl_context() -> ssl.SSLContext:
    """HTTPS 憑證設定（仍然完整驗證憑證，不是關閉安全檢查）

    Python 3.13 以後預設「嚴格憑證檢查」，內政部網站的憑證缺少 Subject Key Identifier，
    會出現 CERTIFICATE_VERIFY_FAILED。做法：
      1. 優先用 truststore：改用 Windows / macOS 內建的憑證驗證
      2. 沒有 truststore 就用 Python 內建驗證，只關掉「嚴格模式」這一項
    """
    global _ssl_ctx
    if _ssl_ctx is None:
        try:
            import truststore  # type: ignore
            _ssl_ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except ImportError:
            _ssl_ctx = ssl.create_default_context()
            if hasattr(ssl, "VERIFY_X509_STRICT"):
                _ssl_ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return _ssl_ctx


def current_season(today: date = None) -> str:
    today = today or date.today()
    return f"{today.year - 1911}S{(today.month - 1) // 3 + 1}"


def previous_seasons(start: str, n: int) -> List[str]:
    """'115S3', 3 → ['115S3', '115S2', '115S1']"""
    y, q = map(int, start.split("S"))
    out = []
    for _ in range(n):
        out.append(f"{y}S{q}")
        q -= 1
        if q == 0:
            y, q = y - 1, 4
    return out


def season_order(stem: str) -> Tuple[int, int]:
    try:
        y, q = stem.split("_")[-1].upper().split("S")
        return int(y), int(q)
    except ValueError:
        return 0, 0


_progress: Dict[str, str] = {}          # 每一季的下載狀態，給進度列顯示
_progress_lock = threading.Lock()


def _set_progress(season, text):
    with _progress_lock:
        _progress[season] = text


def zip_ok(path: Path) -> bool:
    """檢查 zip 是否完整（下載中斷的檔案會解不開）"""
    try:
        with zipfile.ZipFile(path) as zf:
            return zf.testzip() is None
    except (zipfile.BadZipFile, OSError):
        return False


def download_season(season: str) -> Path:
    """下載某一季的 zip 到 price_data/raw/（邊下載邊寫檔、記錄進度），已經下載過就直接用"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    path = RAW_DIR / f"lvr_{season}.zip"
    if path.exists():
        if zip_ok(path):
            _set_progress(season, "已下載過")
            return path
        path.unlink()                         # 之前下載不完整，刪掉重抓
    part = path.with_suffix(".part")          # 下載中途中斷不會留下壞掉的 zip
    last_err = None
    for attempt in range(3):
        try:
            _set_progress(season, "連線中")
            req = urllib.request.Request(SEASON_URL.format(season=season), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=180, context=ssl_context()) as resp, part.open("wb") as f:
                total = int(resp.headers.get("Content-Length") or 0)
                done, t0, first = 0, time.time(), True
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    if first and not chunk.startswith(b"PK"):
                        raise ValueError("下載到的不是 zip（這一季可能還沒公布）")
                    first = False
                    f.write(chunk)
                    done += len(chunk)
                    speed = done / 1024 / max(time.time() - t0, 0.1)
                    pct = f"{done * 100 // total}% " if total else ""
                    _set_progress(season, f"{pct}{done / 1e6:.1f}MB {speed:.0f}KB/s")
            if done == 0:
                raise ValueError("下載到空檔案（這一季可能還沒公布）")
            if total and done < total:
                raise ConnectionError(f"傳到一半斷線（{done / 1e6:.1f}/{total / 1e6:.1f} MB）")
            if not zip_ok(part):
                raise ConnectionError("下載的檔案不完整")
            part.replace(path)
            _set_progress(season, f"完成 {done / 1e6:.1f}MB")
            return path
        except (urllib.error.URLError, ValueError, TimeoutError, ConnectionError, OSError) as e:
            last_err = e
            part.unlink(missing_ok=True)
            if isinstance(e, ValueError):
                break
            _set_progress(season, f"重試 {attempt + 1}/3")
            time.sleep(3 * (attempt + 1))
    _set_progress(season, "失敗")
    raise RuntimeError(f"{season} 下載失敗：{last_err}")


def download_many(seasons: List[str], need: Optional[int] = None) -> List[Path]:
    """同時下載多季並顯示進度。need：要成功幾季就停（最新一兩季可能還沒公布，會往前補）"""
    need = need or len(seasons)
    results: Dict[str, Path] = {}
    queue = list(seasons)
    stop = threading.Event()

    def show():
        while not stop.wait(1.0):
            with _progress_lock:
                active = [f"{k} {v}" for k, v in _progress.items() if not v.startswith(("完成", "已下載", "失敗"))]
            line = f"  已完成 {len(results)}/{need} 季" + (f"｜{'｜'.join(active)}" if active else "")
            print("\r" + line[:150].ljust(150), end="", flush=True)

    printer = threading.Thread(target=show, daemon=True)
    printer.start()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS) as pool:
            running = {}
            while queue or running:
                while queue and len(running) < PARALLEL_DOWNLOADS and len(results) + len(running) < need:
                    s = queue.pop(0)
                    running[pool.submit(download_season, s)] = s
                if not running:
                    break
                done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
                for fut in done:
                    s = running.pop(fut)
                    try:
                        results[s] = fut.result()
                        print(f"\r  {s}：{_progress.get(s, '完成')}".ljust(150), flush=True)
                    except RuntimeError as e:
                        print(f"\r  略過 {s}（{e}）".ljust(150), flush=True)
                if len(results) >= need:
                    break
    finally:
        stop.set()
        printer.join()
        print("\r".ljust(150) + "\r", end="")
    return list(results.values())


def _key(s: str) -> str:
    return re.sub(r"[\s\-－()（）]", "", norm_text(s))


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def iter_zip(path: Path, letters: Optional[Iterable[str]] = None) -> Iterator[dict]:
    """讀一個季度 zip，逐筆產生統一格式的交易紀錄；letters 指定只讀哪些縣市（例如 {"E"} = 高雄）"""
    letters = {l.upper() for l in letters} if letters else None
    with zipfile.ZipFile(path) as zf:
        for name in zf.namelist():
            m = re.match(r"^(?:.*/)?([a-z])_lvr_land_([ab])\.csv$", name, re.I)
            if not m:
                continue          # 租賃（_c）、明細表（_land/_park/_build）不處理
            letter, kind = m.group(1).upper(), m.group(2).upper()
            if (letters and letter not in letters) or letter not in COUNTY_BY_LETTER:
                continue
            yield from _iter_csv(_decode(zf.read(name)), COUNTY_BY_LETTER[letter], FILE_KINDS[kind], path.stem)


def _parse_line(line: str) -> List[str]:
    return next(csv.reader([line]), [])


def _iter_csv(text: str, county: str, category: str, origin: str) -> Iterator[dict]:
    """一行一行獨立解析：實價登錄有些建案名稱含有 " 或逗號（例如「心樂埕2"C棟」「B1,B2棟」），
    整份檔案一起用 csv 讀會被一個引號弄亂整個檔案，所以每一行分開處理"""
    lines = text.splitlines()
    if not lines:
        return
    header = _parse_line(lines[0])
    ncol = len(header)
    idx = {_key(h): i for i, h in enumerate(header)}
    cols = {}
    for field, names in COLUMN_ALIASES.items():
        hit = next((idx[_key(n)] for n in names if _key(n) in idx), None)
        if hit is not None:
            cols[field] = hit
    if "total_price" not in cols or "town" not in cols:
        print(f"    ⚠ {county}{category} 欄位對不上，略過（{origin}）")
        return

    def g(row, field):
        i = cols.get(field)
        return row[i] if i is not None and i < len(row) else ""

    for line in lines[1:]:
        if not line.strip():
            continue
        row = _parse_line(line)
        if not row or (row[0][:1].isascii() and row[0][:1].isalpha()):
            continue              # 第二列是英文標題
        if len(row) > ncol:       # 最後幾欄（建案名稱、棟及號）裡有逗號 → 併回最後一欄
            row = row[:ncol - 1] + [",".join(row[ncol - 1:])]
        rec = _to_record(row, g, county, category)
        if rec:
            yield rec


EARLIEST_TRADE = date(1990, 1, 1)
TODAY = date.today()
_TOWN_RE = re.compile(r"^(.{1,4}?[鄉鎮市區])")


def _town_from_address(address: str, county: str) -> str:
    """少數資料「鄉鎮市區」欄空白 → 從地址「台中市東區…」取出區名"""
    rest = address[len(county):] if address.startswith(county) else address
    m = _TOWN_RE.match(rest)
    return m.group(1) if m else ""


def _to_record(row, g, county, category):
    if "建物" not in norm_text(g(row, "target")):
        return None               # 只要有房子的交易（排除純土地、純車位）
    trade = roc_to_date(g(row, "date"))
    area = to_float(g(row, "area_sqm")) / SQM_PER_PING
    p_area = to_float(g(row, "parking_area_sqm")) / SQM_PER_PING
    total = to_float(g(row, "total_price"))
    p_price = to_float(g(row, "parking_price"))
    house_area = area - p_area if area - p_area > 0.5 else area
    house_price = total - p_price if total - p_price > 0 else total
    if not trade or not (EARLIEST_TRADE <= trade <= TODAY) or house_area <= 0 or house_price <= 0:
        return None               # 日期打錯（例如 2315 年）的資料不要
    address = norm_text(g(row, "address"))
    town = norm_text(g(row, "town")) or _town_from_address(address, county)
    built = roc_to_date(g(row, "build_date"))
    note = norm_text(g(row, "note")) + norm_text(g(row, "special_note"))
    btype = sys.intern(norm_text(g(row, "building_type")))
    return {
        "uid": norm_text(g(row, "serial")),
        "source": SOURCE,
        "category": category,
        "county": county,
        "town": sys.intern(town),
        "address": address,
        "trade_date": trade.isoformat(),
        "building_type": btype,
        "main_use": sys.intern(norm_text(g(row, "main_use"))),
        "floor": parse_floor(g(row, "floor")),
        "total_floors": parse_floor(g(row, "total_floors")),
        "area_ping": round(area, 2),
        "parking_area_ping": round(p_area, 2),
        "house_area_ping": round(house_area, 2),
        "total_price": int(total),
        "parking_price": int(p_price),
        "house_price": int(house_price),
        "unit_price_ping": round(house_price / 10000 / house_area, 2),
        "rooms": to_int(g(row, "rooms")),
        "halls": to_int(g(row, "halls")),
        "baths": to_int(g(row, "baths")),
        "build_date": built.isoformat() if built else "",
        "age": round((trade - built).days / 365.25, 1) if built and built <= trade else "",
        "elevator": norm_text(g(row, "elevator")),
        "note": note,
        "special": int(any(k in note for k in SPECIAL_KEYWORDS)),
        "residential": int(any(btype.startswith(t) for t in RESIDENTIAL_TYPES)),
        "project": sys.intern(norm_text(g(row, "project"))) if category == "預售屋" else "",
        "cancelled": bool(norm_text(g(row, "cancel"))),
    }


# ════════════════════════════════════════════════════════════════
# 4. 去除重複
#   第 1 層：同來源、同編號 → 一定是同一筆（不同季度重複收錄或更正），保留最新的
#   第 2 層：不同來源，或同一間房子先登錄「預售屋」、交屋後又登錄「買賣」
#            → 同縣市、同區、同地址、同樓層，坪數、總價、日期都在門檻內，視為同一間
#   同來源、同類別但編號不同（例如同層兩戶）→ 是不同房子，保留
# ════════════════════════════════════════════════════════════════
def fingerprint(r) -> str:
    floor = r.get("floor") if r.get("floor") not in (None, "") else "?"
    return f'{r["county"]}|{r["town"]}|{norm_address(r["address"])}|{floor}'


def _same_house(a, b) -> bool:
    if abs(float(a["house_area_ping"]) - float(b["house_area_ping"])) > DUP_AREA_TOL_PING:
        return False
    pa, pb = float(a["total_price"]), float(b["total_price"])
    if abs(pa - pb) > DUP_PRICE_TOL * max(pa, pb):
        return False
    return abs((date.fromisoformat(a["trade_date"]) - date.fromisoformat(b["trade_date"])).days) <= DUP_DAYS_TOL


def dedupe(records: List[dict]) -> Tuple[List[dict], List[dict]]:
    """回傳（保留的紀錄, 被刪掉的重複紀錄）。records 依讀取順序（舊季度在前）傳入。"""
    removed: List[dict] = []

    by_uid: Dict[tuple, dict] = {}
    no_uid: List[dict] = []
    for r in records:
        if not r.get("uid"):
            no_uid.append(r)
            continue
        k = (r["source"], r["uid"])
        if k in by_uid:
            removed.append({**by_uid[k], "dup_of": f'{r["source"]}:{r["uid"]}', "dup_reason": "同來源同編號（保留較新的檔案）"})
        by_uid[k] = r

    groups: Dict[str, List[dict]] = defaultdict(list)
    for r in list(by_uid.values()) + no_uid:
        r["dup_key"] = fingerprint(r)
        groups[r["dup_key"]].append(r)

    kept: List[dict] = []
    for items in groups.values():
        if len(items) == 1:
            kept.append(items[0])
            continue
        items.sort(key=lambda r: (DUP_PRIORITY.get((r["source"], r["category"]), 10), r["trade_date"]))
        group_kept: List[dict] = []
        absorbed = defaultdict(set)     # 每筆保留紀錄，每種（來源,類別）最多吸收一筆重複
        for r in items:
            kind = (r["source"], r["category"])
            match = next((k for k in group_kept
                          if (k["source"], k["category"]) != kind and kind not in absorbed[id(k)] and _same_house(k, r)),
                         None)
            if match is None:
                group_kept.append(r)
            else:
                absorbed[id(match)].add(kind)
                removed.append({**r, "dup_of": f'{match["source"]}:{match.get("uid", "")}',
                                "dup_reason": f'同一間房子（{match["source"]}{match["category"]} 優先）'})
        kept.extend(group_kept)

    kept.sort(key=lambda r: (r["town"], r["trade_date"]))
    return kept, removed


# ════════════════════════════════════════════════════════════════
# 5. 統計：各區均價、年增率、每年走勢
#   只用成屋買賣、住宅類、非特殊交易；最近 SUMMARY_MONTHS 個月的每坪單價「中位數」
#   （比平均數不容易被豪宅或異常值拉高）；漲跌 = 跟再前 12 個月的中位數比
# ════════════════════════════════════════════════════════════════
def slim(r: dict):
    """只留統計需要的欄位（省記憶體）；不列入統計的回傳 None"""
    if not r["residential"] or r["special"]:
        return None
    return (r["category"], r["county"], r["town"], date.fromisoformat(r["trade_date"]), float(r["unit_price_ping"]))


def _pct(vals, q):
    vals = sorted(vals)
    k = (len(vals) - 1) * q
    f, c = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[f] + (vals[c] - vals[f]) * (k - f)


def summarize(rows, codes):
    """rows：slim() 的 tuple 清單 → (各縣市, 各區, 統計期間)"""
    dates = [d for cat, _, _, d, _ in rows if cat == "買賣"]
    if not dates:
        return [], [], None
    latest = max(dates)
    cur_start = latest - timedelta(days=round(SUMMARY_MONTHS * 30.44))
    prev_start = cur_start - timedelta(days=365)

    cur, prev, pre = defaultdict(list), defaultdict(list), defaultdict(list)
    for cat, county, town, d, unit in rows:
        if d <= prev_start:
            continue
        for key in ((county, town), (county,)):
            if cat == "預售屋":
                if d > cur_start:
                    pre[key].append(unit)
            elif d > cur_start:
                cur[key].append(unit)
            else:
                prev[key].append(unit)

    county_code = {c: v["county_code"] for (c, _), v in codes.items()}
    towns, counties = [], []
    for key in sorted(set(cur) | set(prev) | set(pre)):
        vals = cur.get(key, [])
        ok = len(vals) >= MIN_SAMPLES
        med = statistics.median(vals) if vals else None
        prev_med = statistics.median(prev[key]) if len(prev.get(key, [])) >= MIN_SAMPLES else None
        row = {
            "count": len(vals),
            "median": round(med, 2) if vals else None,
            "mean": round(statistics.fmean(vals), 2) if vals else None,
            "p25": round(_pct(vals, 0.25), 2) if vals else None,
            "p75": round(_pct(vals, 0.75), 2) if vals else None,
            "price": round(med, 2) if ok else None,
            "change": round((med / prev_med - 1) * 100, 1) if ok and prev_med else None,
            "prev_median": round(prev_med, 2) if prev_med else None,
            "presale_count": len(pre.get(key, [])),
            "presale_median": round(statistics.median(pre[key]), 2) if pre.get(key) else None,
        }
        if len(key) == 2:
            c = codes.get(key, {})
            towns.append({"county": key[0], "town": key[1], "town_code": c.get("town_code", ""),
                          "county_code": c.get("county_code", ""), **row})
        else:
            counties.append({"county": key[0], "county_code": county_code.get(key[0], ""), **row})
    return counties, towns, f"{cur_start + timedelta(days=1):%Y-%m-%d} ~ {latest:%Y-%m-%d}"


def yearly(rows, codes) -> List[dict]:
    """各區、各縣市每年的每坪中位數（之後做走勢預測用）"""
    buckets = defaultdict(list)
    for cat, county, town, d, unit in rows:
        if cat == "買賣":
            buckets[(county, town, d.year)].append(unit)
            buckets[(county, "（全縣市）", d.year)].append(unit)
    return [{"county": county, "town": town, "town_code": codes.get((county, town), {}).get("town_code", ""),
             "year": y, "count": len(v), "median": round(statistics.median(v), 2), "mean": round(statistics.fmean(v), 2)}
            for (county, town, y), v in sorted(buckets.items())]


_ROAD_RE = re.compile(r"^(.*?(?:路|街|大道)(?:[一二三四五六七八九十]段)?)")


class PresaleProjects:
    """從實價登錄「預售屋」整理各區的新建案：建案名稱、第一筆／最後一筆簽約、戶數、每坪單價中位數"""

    def __init__(self):
        self.acc = {}

    def add(self, records):
        seen = {}
        for r in records:
            if r["category"] != "預售屋":
                continue
            seen[r["uid"] or id(r)] = r              # 同一筆編號只算一次（後面季度的更正為準）
        for r in seen.values():
            if not r.get("project") or r.get("cancelled"):
                continue
            name = r["project"].replace("?", "").replace("\uFFFD", "").strip(" _-")
            if not name:
                continue
            key = (r["county"], r["town"], name)
            a = self.acc.get(key)
            if a is None:
                a = self.acc[key] = {"first": r["trade_date"], "last": r["trade_date"], "units": 0,
                                     "prices": [], "types": defaultdict(int), "floors": 0, "roads": defaultdict(int)}
            a["first"] = min(a["first"], r["trade_date"])
            a["last"] = max(a["last"], r["trade_date"])
            a["units"] += 1
            if r["residential"] and not r["special"]:
                a["prices"].append(float(r["unit_price_ping"]))
            a["types"][r["building_type"]] += 1
            a["floors"] = max(a["floors"], r["total_floors"] or 0)
            addr = r["address"]
            for pre in (r["county"], r["county"].replace("台", "臺"), r["town"]):
                if addr.startswith(pre):
                    addr = addr[len(pre):]
            m = _ROAD_RE.match(addr)
            if m:
                a["roads"][m.group(1)] += 1

    def rows(self, codes, window_start: str, min_units: int = 5) -> List[dict]:
        out = []
        for (county, town, name), a in self.acc.items():
            if a["units"] < min_units:
                continue
            out.append({
                "county": county, "town": town, "town_code": codes.get((county, town), {}).get("town_code", ""),
                "name": name, "first": a["first"], "last": a["last"], "units": a["units"],
                "price": round(statistics.median(a["prices"]), 1) if a["prices"] else None,
                "type": max(a["types"], key=a["types"].get) if a["types"] else "",
                "floors": a["floors"] or None,
                "road": max(a["roads"], key=a["roads"].get) if a["roads"] else "",
                # 第一筆簽約落在資料期間的頭一季 → 可能更早就開賣了
                "before_window": a["first"] < window_start,
            })
        out.sort(key=lambda r: (r["county"], r["town"], r["first"]), reverse=False)
        return out


def write_presale(rows, codes):
    """backend/data/presale.json：{"towns": {TOWNCODE: [...]}, "counties": {縣市: [...]}}，新的在前"""
    towns, counties = defaultdict(list), defaultdict(list)
    for r in sorted(rows, key=lambda r: r["first"], reverse=True):
        item = {k: r[k] for k in ("name", "road", "first", "last", "units", "price", "type", "floors", "before_window")}
        if r["town_code"]:
            towns[r["town_code"]].append(item)
        else:                                  # 新竹市、嘉義市不分區
            counties[r["county"]].append(item)
    BACKEND_PRESALE.write_text(json.dumps({"towns": towns, "counties": counties}, ensure_ascii=False,
                                          separators=(",", ":")) + "\n", encoding="utf-8")


def _quarter(d: date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def quarterly(rows, first_quarter: str = "") -> Dict[tuple, List[list]]:
    """各區、各縣市每一季的每坪中位數 → {(縣市, 區) 或 (縣市,): [[季, 中位數, 筆數], ...]}
    first_quarter：最早那一季資料檔的申報季（例如 2021Q4）；更早成交的只有零星補登，不列入
    頭尾不完整的季（實價登錄是成交後才申報，最新一季的筆數會偏少）會剪掉"""
    buckets = defaultdict(list)
    for cat, county, town, d, unit in rows:
        if cat == "買賣" and _quarter(d) >= first_quarter:
            q = _quarter(d)
            buckets[(county, town, q)].append(unit)
            buckets[(county, None, q)].append(unit)
    series = defaultdict(list)
    for (county, town, q), v in sorted(buckets.items(), key=lambda kv: kv[0][2]):
        series[(county, town) if town else (county,)].append([q, round(statistics.median(v), 2), len(v)])
    out = {}
    for key, pts in series.items():
        if len(pts) >= 3:
            typical = statistics.median(p[2] for p in pts)
            while pts and pts[0][2] < typical * 0.4:
                pts = pts[1:]
            while pts and pts[-1][2] < typical * 0.4:
                pts = pts[:-1]
        pts = [p for p in pts if p[2] >= MIN_QUARTER_SAMPLES]
        if pts:
            out[key] = pts
    return out


def coverage_changes(previous, current):
    def covered(data):
        return {(code,q) for code,t in data.get("towns", {}).items() for q,_,_ in t.get("history", [])}

    before, after = covered(previous), covered(current)
    new = sorted(after-before)
    return {
        "new_quarters": sorted({q for _,q in after}-{q for _,q in before}),
        "added": new, "removed": sorted(before-after),
        "first_towns": sorted({code for code,_ in after}-{code for code,_ in before}),
    }


def write_site_data(counties, towns, period, codes, history=None, diagnostics=None):
    """寫回 backend/data/data.json，網站重新整理就會依新的均價上色"""
    c_map = {c["county_code"]: c for c in counties if c["county_code"]}
    t_map = {t["town_code"]: t for t in towns if t["town_code"]}
    # 實價登錄的新竹市、嘉義市不分區（區名就寫「新竹市」）→ 各區都用全市的價格
    by_county = {t["county"] for t in towns if t["town_code"]}
    for t in towns:
        if t["town"] == t["county"] and t["county"] not in by_county:
            for (c, _), v in codes.items():
                if c == t["county"]:
                    t_map.setdefault(v["town_code"], t)

    history = history or {}

    def entry(s, key=None):
        e = ({"price": None, "mean": None, "change": None, "count": s["count"] if s else 0} if not s or s["price"] is None
             else {field: s[field] for field in ("price", "mean", "change", "count")})
        if key and history.get(key):
            e["history"] = history[key]
        return e

    def town_key(t):
        if not t:
            return None
        # 新竹市、嘉義市不分區：實價登錄的區名就是市名
        return (t["county"], t["town"]) if t["town"] != t["county"] else (t["county"],)

    c_key = {c["county_code"]: (c["county"],) for c in counties if c["county_code"]}

    updated = f"實價登錄 {period}（成屋買賣）"
    site = {
        "_說明": "實價登錄住宅成屋買賣，排除特殊交易。price 為每坪單價中位數，mean 為同批成交每坪單價的算術平均數（萬元/坪）。",
        "updated": updated,
        "counties": {c: entry(c_map.get(c), c_key.get(c)) for c in sorted({v["county_code"] for v in codes.values()})},
        "towns": {t: {**entry(t_map.get(t), town_key(t_map.get(t))), "updated": updated}
                  for t in sorted(v["town_code"] for v in codes.values())},
    }
    if diagnostics is not None:
        for (county, town), ids in codes.items():
            counts = diagnostics.get((county,town)) or diagnostics.get((county,county))
            if counts and ids["town_code"] in site["towns"]:
                site["towns"][ids["town_code"]]["quarter_counts"] = counts
    previous = json.loads(BACKEND_DATA.read_text(encoding="utf8")) if BACKEND_DATA.exists() else {}
    changes = coverage_changes(previous,site)
    if previous.get("towns") == site["towns"] and previous.get("updated") == updated:
        changes = previous.get("coverage_changes",changes)
    site["coverage_changes"] = changes
    from tempfile import NamedTemporaryFile
    with NamedTemporaryFile("w",encoding="utf-8",dir=BACKEND_DATA.parent,delete=False) as temp:
        json.dump(site,temp,ensure_ascii=False,indent=1)
        temp.write("\n")
    Path(temp.name).replace(BACKEND_DATA)


# ════════════════════════════════════════════════════════════════
# 6. 主程式
# ════════════════════════════════════════════════════════════════
def write_csv(path: Path, rows, fields, append=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append and path.exists() else "w"
    with path.open(mode, encoding="utf-8" if mode == "a" else "utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if mode == "w":
            w.writeheader()
        w.writerows(rows)


def ensure_truststore():
    """第一次執行自動安裝 truststore（讓 Python 用系統憑證驗證政府網站）"""
    try:
        import truststore  # noqa: F401
    except ImportError:
        print("  第一次執行：安裝 truststore（用系統憑證驗證網站）…")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "truststore"])
        except Exception:
            print("  ⚠ 安裝失敗，改用 Python 內建驗證")


def collect_zips(latest: int, seasons: Optional[List[str]], offline: bool) -> List[Path]:
    zips = []
    if not offline:
        ensure_truststore()
        print(f"① 下載實價登錄資料（最近 {latest} 季）" if not seasons else "① 下載指定季度")
        wanted = seasons or previous_seasons(current_season(), latest + 2)   # 最新一兩季可能還沒公布
        print(f"  同時下載 {PARALLEL_DOWNLOADS} 季，中途中斷可以重新執行，已下載的季度不會重抓")
        zips = download_many(wanted, None if seasons else latest)
        if not zips:
            print("  ⚠ 一季都沒下載成功，改用 price_data/raw/ 裡已有的檔案")
    else:
        print("① 離線模式：只用 price_data/raw/ 裡的檔案")
    if offline or not zips:
        zips = sorted(RAW_DIR.glob("*.zip")) if RAW_DIR.exists() else []
    bad = [z for z in zips if not zip_ok(z)]
    for z in bad:
        print(f"  ⚠ {z.name} 不完整，已略過（重新執行會自動重新下載）")
    zips = [z for z in zips if z not in bad]
    return sorted(set(zips), key=lambda p: season_order(p.stem))   # 舊的在前，去重時保留新的


def run(latest: int = DEFAULT_SEASONS, seasons: Optional[List[str]] = None,
        offline: bool = False, update_site: bool = True, *, archives=None):
    t0 = time.time()
    zips = collect_zips(latest, seasons, offline) if archives is None else archives
    if not zips:
        print("沒有任何資料檔可以處理。可以到 https://plvr.land.moi.gov.tw/DownloadOpenData "
              "手動下載「非本期」CSV 格式的 zip，放進 price_data/raw/ 再用 --offline 執行。")
        return

    print(f"② 解析＋去重 {len(zips)} 個季度（{zips[0].stem} ~ {zips[-1].stem}），一個縣市一個縣市處理")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("transactions.csv", "duplicates.csv"):
        (OUTPUT_DIR / name).unlink(missing_ok=True)
    codes = load_town_codes()

    diagnostics = defaultdict(lambda: defaultdict(lambda: [0,0]))
    stats_rows, n_in, n_kept, n_dup, missing = [], 0, 0, 0, set()
    presale = PresaleProjects()
    for letter, county in COUNTY_BY_LETTER.items():
        records = [r for z in zips for r in iter_zip(z, letters={letter})]
        if not records:
            continue
        for r in records:
            if r["category"] == "買賣":
                q = _quarter(date.fromisoformat(r["trade_date"]))
                diagnostics[(county,r["town"])][q][0] += 1
        presale.add(records)
        kept, removed = dedupe(records)
        for r in kept:
            hit = codes.get((r["county"], r["town"]))
            r["town_code"] = hit["town_code"] if hit else ""
            if not hit and r["town"] != r["county"]:   # 新竹市、嘉義市不分區是正常的
                missing.add(r["county"] + r["town"])
        write_csv(OUTPUT_DIR / "transactions.csv", kept, RECORD_FIELDS, append=True)
        write_csv(OUTPUT_DIR / "duplicates.csv", removed, RECORD_FIELDS + ["dup_of", "dup_reason"], append=True)
        for item in map(slim, kept):
            if item:
                stats_rows.append(item)
                category, city, district, day, _ = item
                if category == "買賣":
                    diagnostics[(city,district)][_quarter(day)][1] += 1
        n_in, n_kept, n_dup = n_in + len(records), n_kept + len(kept), n_dup + len(removed)
        print(f"  {county}：{len(records):>8,} 筆 → 保留 {len(kept):>8,}，重複 {len(removed):>6,}")
        del records, kept, removed
    print(f"  合計 {n_in:,} 筆 → 保留 {n_kept:,} 筆，刪除重複 {n_dup:,} 筆")
    if missing:
        m = sorted(missing)
        print(f"  ⚠ 這些區名對不到地圖代碼（不影響 CSV）：{'、'.join(m[:10])}{' …' if len(m) > 10 else ''}")

    print("③ 計算各區每坪均價")
    counties, towns, period = summarize(stats_rows, codes)
    sum_fields = ["count", "median", "mean", "p25", "p75", "price", "change", "prev_median",
                  "presale_count", "presale_median"]
    write_csv(OUTPUT_DIR / "district_summary.csv", towns, ["county", "town", "town_code", "county_code"] + sum_fields)
    write_csv(OUTPUT_DIR / "county_summary.csv", counties, ["county", "county_code"] + sum_fields)
    write_csv(OUTPUT_DIR / "yearly_summary.csv", yearly(stats_rows, codes),
              ["county", "town", "town_code", "year", "count", "median", "mean"])
    print(f"  輸出到 {OUTPUT_DIR}")

    fy, fq = season_order(zips[0].stem)
    history = quarterly(stats_rows, f"{fy + 1911}Q{fq}" if fy else "")
    q_rows = [{"county": k[0], "town": k[1] if len(k) == 2 else "（全縣市）",
               "town_code": codes.get(k, {}).get("town_code", "") if len(k) == 2 else "",
               "quarter": q, "median": m, "count": n} for k, pts in sorted(history.items()) for q, m, n in pts]
    write_csv(OUTPUT_DIR / "quarterly_summary.csv", q_rows, ["county", "town", "town_code", "quarter", "median", "count"])

    window_start = f"{fy + 1911:04d}-{(fq - 1) * 3 + 1:02d}-01" if fy else ""
    p_rows = presale.rows(codes, window_start)
    write_csv(OUTPUT_DIR / "presale_projects.csv", p_rows,
              ["county", "town", "town_code", "name", "road", "first", "last", "units", "price", "type", "floors", "before_window"])
    print(f"  預售屋建案 {len(p_rows):,} 個 → presale_projects.csv")

    if period and update_site:
        write_site_data(counties, towns, period, codes, history, diagnostics)
        write_presale(p_rows, codes)
        from backend.ledger import record
        record()
        priced = sum(1 for t in towns if t["price"] is not None)
        print(f"④ 更新網站資料：期間 {period}，{priced} 個區有均價 → backend/data/data.json")
    print(f"完成，用時 {time.time() - t0:.0f} 秒。")
    return period


def main(argv=None):
    ap = argparse.ArgumentParser(description="收集實價登錄房價、去重、輸出 CSV、更新網站資料")
    ap.add_argument("--latest", type=int, default=DEFAULT_SEASONS, help=f"抓最近幾季（預設 {DEFAULT_SEASONS} 季）")
    ap.add_argument("--seasons", nargs="*", help="指定季度，例如 114S1 114S2")
    ap.add_argument("--offline", action="store_true", help="不下載，只用 price_data/raw/ 裡的 zip")
    ap.add_argument("--no-site", action="store_true", help="不更新網站資料")
    a = ap.parse_args(argv)
    run(a.latest, a.seasons, a.offline, not a.no_site)


if __name__ == "__main__":
    main()
