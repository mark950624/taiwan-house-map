"""資料存取層

API 只透過這裡的函式拿資料。讀 backend/data/ 裡的資料檔（路徑設定在 config.py），
之後接上真正的資料庫（SQLite / PostgreSQL）或你的爬蟲、預測模型結果時，
只要改這個檔案裡的函式，app.py 和前端都不用動。
"""
import csv
import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

import config

DATA_FILE = config.PRICE_JSON
PRICE_RELEASE = config.SITE_DATA_DIR / "price-release.json"


def data_version():
    from .ledger import DB
    files = (DATA_FILE, PRICE_RELEASE, config.EVENTS_CSV, config.PRESALE_JSON, config.PROJECT_COORDS_CSV, DB)
    return _digest_files(tuple((p, p.stat().st_mtime_ns) for p in files if p.exists()))


@lru_cache(maxsize=1)
def _digest_files(files):
    digest = hashlib.sha256()
    for path, _ in files:
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _load_data() -> dict:
    return _read_price_version(DATA_FILE.stat().st_mtime_ns)


@lru_cache(maxsize=1)
def _read_price_version(stamp) -> dict:
    with DATA_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def get_overview() -> dict:
    """回傳各縣市、各區的每坪均價與漲跌（只要地圖上色需要的欄位）"""
    from .ledger import history
    from .ridge import report
    data = _load_data()
    return {
        "version": data_version(),
        "price_imported_at": json.loads(PRICE_RELEASE.read_text(encoding="utf8"))["imported_at"] if PRICE_RELEASE.exists() else None,
        "ridge": report()[0],
        "coverage_changes": data.get("coverage_changes"),
        "quarterly": {code: t["history"] for code, t in data.get("towns", {}).items() if t.get("history")},
        "tracking": history(),
        "counties": data.get("counties", {}),
        "towns": {
            code: {"price": t.get("price"), "change": t.get("change"), "count": t.get("count")}
            for code, t in data.get("towns", {}).items()
        },
        "updated": data.get("updated"),
    }


def get_town_detail(town_code: str) -> Optional[dict]:
    """回傳單一區的完整資料；房價和政策建設都沒有才回傳 None（API 會回 404）"""
    town = _load_data().get("towns", {}).get(town_code)
    policies, projects = _town_events(town_code)
    if town is None and not policies and not projects and not _town_presale(town_code):
        return None
    detail = {"code": town_code, **(town or {})}
    names = _town_names().get(town_code)
    if names:
        county = _load_data().get("counties", {}).get(names[2]) or {}
        detail["county_name"] = names[0]
        if county.get("history"):
            detail["county_history"] = county["history"]
    if policies:
        detail["policies"] = policies
    if projects:
        detail["projects"] = projects
    presale = _town_presale(town_code)
    if presale:
        detail["presale"] = presale
    from .analysis import forecast, comparable_towns
    if names:
        detail["peers"] = comparable_towns(town_code, names, detail, _load_data()["towns"], _town_names())
    _events()
    detail['forecast'] = forecast(town_code, detail, DATA_FILE.stat().st_mtime_ns, _events_cache['mtime'])
    from .ledger import history
    detail['tracking'] = history(town_code)
    from .ridge import report
    detail['ridge'] = report()[1].get(town_code)
    return detail


# ---------------------------------------------------------------------------
# 政策與建設（pipeline/events.py 產生的 backend/data/events.csv）
# ---------------------------------------------------------------------------

EVENTS_FILE = config.EVENTS_CSV
TOWNS_JS = config.TOWNS_TOPO
CITYWIDE = {"新竹市", "嘉義市"}          # 實價登錄只有全市資料的市，建設一律算全市


def _norm(s: str) -> str:
    return (s or "").replace("臺", "台").strip()


def _split(s: str) -> list:
    return [p.strip() for p in re.split(r"[、,，/／\s]+", _norm(s)) if p.strip()]


@lru_cache(maxsize=1)
def _topology() -> dict:
    """讀前端地圖用的 frontend/data/taiwan-towns.js（行政區代碼、名稱）"""
    try:
        text = TOWNS_JS.read_text(encoding="utf-8")
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=1)
def _town_names() -> dict:
    """TOWNCODE → (縣市, 區, COUNTYCODE)"""
    out = {}
    for g in _topology().get("objects", {}).get("towns", {}).get("geometries", []):
        p = g.get("properties") or {}
        if p.get("TOWNCODE"):
            out[p["TOWNCODE"]] = (_norm(p.get("COUNTYNAME")), _norm(p.get("TOWNNAME")), p.get("COUNTYCODE", ""))
    return out


@lru_cache(maxsize=1)
def _name_index() -> tuple:
    """(縣市, 區) → TOWNCODE、縣市 → COUNTYCODE"""
    towns, counties = {}, {}
    for code, (county, town, ccode) in _town_names().items():
        towns[(county, town)] = code
        counties[county] = ccode
    return towns, counties


def _read_csv_rows(path: Path) -> list:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp950", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return list(csv.DictReader(text.splitlines()))


def _pick_source(s: str) -> Optional[str]:
    urls = [u for u in (s or "").split() if u.startswith("http")]
    if not urls:
        return None
    direct = [u for u in urls if "news.google.com" not in u]
    return (direct or urls)[0]


_events_cache = {"mtime": None, "rows": []}


def _events() -> list:
    """讀 events.csv；檔案有更新（mtime 變了）就重讀，不用重開伺服器"""
    try:
        mtime = EVENTS_FILE.stat().st_mtime
    except OSError:
        return []
    if _events_cache["mtime"] != mtime:
        try:
            _events_cache["rows"] = _read_csv_rows(EVENTS_FILE)
            _events_cache["mtime"] = mtime
        except OSError:
            return _events_cache["rows"]
    return _events_cache["rows"]


def _area_scope(row: dict, county: str, town: str) -> Optional[str]:
    """這筆資料跟 (縣市, 區) 的關係：'本區'、'全市'、'全國'，不相關回傳 None"""
    counties = _split(row.get("縣市"))
    if not counties or "全國" in counties:
        return "全國"
    if county not in counties:
        return None
    if county in CITYWIDE:
        return "全市"
    entries = _split(row.get("行政區"))
    mine = []
    for e in entries:
        hit = next((c for c in counties if e.startswith(c)), None)
        if hit:                                   # 「台北市中正區」這種跨縣市寫法
            if hit == county:
                mine.append(e[len(hit):])
        elif len(counties) == 1:                  # 只寫「中正區」
            mine.append(e)
    if not entries or (mine and "" in mine):      # 沒寫區或只寫縣市名
        return "全市"
    if not mine:
        return None                               # 有寫區，但都是別的縣市的
    return "本區" if town in mine else None


def _date_key(d: str) -> str:
    return (d or "").ljust(10, "0")


def _town_events(town_code: str) -> tuple:
    names = _town_names().get(town_code)
    if not names:
        return [], []
    county, town, _ = names
    policies, projects = [], {}
    for r in _events():
        kind = r.get("類型", "")
        scope = _area_scope(r, county, town)
        if scope is None:
            continue
        if kind in ("政策", "事件"):
            policies.append({
                "title": r.get("名稱", ""),
                "desc": r.get("說明") or None,
                "kind": kind,
                "date": r.get("日期") or None,
                "date_type": r.get("日期性質") or None,
                "direction": r.get("方向") or None,
                "category": r.get("分類") or None,
                "issuer": r.get("發布單位") or None,
                "scope": scope,
                "origin": r.get("來源方式") or None,
                "source": _pick_source(r.get("來源")),
            })
        elif kind == "建設":
            pid = r.get("編號") or r.get("名稱")
            p = projects.setdefault(pid, {
                "name": r.get("名稱", ""),
                "desc": r.get("說明") or None,
                "type": r.get("分類") or None,
                "direction": r.get("方向") or None,
                "scope": scope,
                "source": _pick_source(r.get("來源")),
                "milestones": [],
            })
            if r.get("節點") or r.get("日期"):
                p["milestones"].append({
                    "label": r.get("節點") or "",
                    "date": r.get("日期") or None,
                    "status": r.get("狀態") or None,
                    "origin": r.get("來源方式") or None,
                })
    policies.sort(key=lambda p: _date_key(p["date"]), reverse=True)
    order = {"本區": 0, "全市": 1, "全國": 2}
    plist = list(projects.values())
    for p in plist:
        p["milestones"].sort(key=lambda m: _date_key(m["date"]))
    plist.sort(key=lambda p: max((_date_key(m["date"]) for m in p["milestones"]), default=""), reverse=True)
    plist.sort(key=lambda p: order.get(p["scope"], 3))      # 本區優先，同層級內新的在前
    return policies, plist


def _project_places(row: dict) -> tuple:
    """建設經過的 (TOWNCODE 清單, 只到縣市層級的 COUNTYCODE 清單)，依 行政區 欄位的順序"""
    tidx, cidx = _name_index()
    counties = [c for c in _split(row.get("縣市")) if c in cidx]
    towns, whole = [], []
    for e in _split(row.get("行政區")):
        hit = next((c for c in sorted(counties, key=len, reverse=True) if e.startswith(c)), None)
        county, town = (hit, e[len(hit):]) if hit else ((counties[0], e) if len(counties) == 1 else (None, e))
        if county is None:
            continue
        if not town or county in CITYWIDE:
            if county not in whole:
                whole.append(county)
        elif (county, town) in tidx and tidx[(county, town)] not in towns:
            towns.append(tidx[(county, town)])
    covered = {_town_names()[t][0] for t in towns} | set(whole)
    whole += [c for c in counties if c not in covered]       # 有寫縣市、沒寫到它的區 → 整個縣市
    return towns, [cidx[c] for c in whole]


PRESALE_FILE = config.PRESALE_JSON
_presale_cache = {"mtime": None, "data": {}}


def _presale() -> dict:
    """pipeline/price.py 從實價登錄預售屋整理出的新建案；檔案更新就重讀"""
    try:
        mtime = PRESALE_FILE.stat().st_mtime
    except OSError:
        return {}
    if _presale_cache["mtime"] != mtime:
        try:
            _presale_cache["data"] = json.loads(PRESALE_FILE.read_text(encoding="utf-8"))
            _presale_cache["mtime"] = mtime
        except (OSError, ValueError):
            pass
    return _presale_cache["data"]


def _town_presale(town_code: str) -> list:
    data = _presale()
    names = _town_names().get(town_code)
    lst = data.get("towns", {}).get(town_code)
    if lst is None and names and names[0] in CITYWIDE:       # 新竹市、嘉義市不分區
        lst = data.get("counties", {}).get(names[0])
    return lst or []


COORDS_FILE = config.PROJECT_COORDS_CSV
# 經緯度 → 地圖座標（taiwan-towns.js 的 mercatorTw，用台鐵車站位置擬合，誤差約數百公尺；離島插圖不適用）
_LL2XY = ((159.37175, 3.24534, -19006.0302), (0.24100, -9153.27681, 4152.78380))
END_RE = re.compile(r"通車|完工|竣工|落成|啟用|營運|成圓|量產|放量|開幕")
_coords_cache = {"mtime": None, "data": {}}


def _ll2xy(lat: float, lng: float) -> tuple:
    m = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))
    (a, b, c), (d, e, f) = _LL2XY
    return (round(a * lng + b * m + c, 3), round(d * lng + e * m + f, 3))


def _coords() -> dict:
    """project_coords.csv：編號 → 折線段（地圖座標）。格式「緯度,經度;緯度,經度|下一段」"""
    try:
        mt = COORDS_FILE.stat().st_mtime
    except OSError:
        return {}
    if _coords_cache["mtime"] != mt:
        data = {}
        with COORDS_FILE.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(line for line in f if not line.startswith("#")):
                parts = []
                for seg in (r.get("座標") or "").split("|"):
                    pts = []
                    for pt in seg.split(";"):
                        try:
                            lat, lng = (float(v) for v in pt.split(","))
                            pts.append(_ll2xy(lat, lng))
                        except ValueError:
                            pass
                    if pts:
                        parts.append(pts)
                if parts:
                    data[(r.get("編號") or "").strip()] = parts
                    data["名稱:" + (r.get("名稱") or "").strip()] = parts
        _coords_cache.update(mtime=mt, data=data)
    return _coords_cache["data"]


def _is_done(milestones: list) -> bool:
    """沒有預計中的節點，而且最後一個節點是通車／完工之類 → 已蓋完"""
    if not milestones or any(m.get("status") == "預計" for m in milestones):
        return False
    return bool(END_RE.search(milestones[-1].get("label") or ""))


def get_projects() -> list:
    """所有建設（地圖標記用）：每案一筆，含經過的行政區代碼與里程碑"""
    projects = {}
    for r in _events():
        if r.get("類型") != "建設":
            continue
        pid = r.get("編號") or r.get("名稱")
        p = projects.get(pid)
        if p is None:
            towns, counties = _project_places(r)
            if not towns and not counties:
                continue
            p = projects[pid] = {
                "id": pid, "name": r.get("名稱", ""), "type": r.get("分類") or None,
                "direction": r.get("方向") or None, "desc": r.get("說明") or None,
                "source": _pick_source(r.get("來源")), "towns": towns, "counties": counties, "milestones": [],
            }
        if r.get("節點") or r.get("日期"):
            p["milestones"].append({"label": r.get("節點") or "", "date": r.get("日期") or None,
                                    "status": r.get("狀態") or None, "origin": r.get("來源方式") or None})
    coords = _coords()
    for p in projects.values():
        p["milestones"].sort(key=lambda m: _date_key(m["date"]))
        p["coords"] = coords.get(p["id"]) or coords.get("名稱:" + p["name"]) or []
        p["done"] = _is_done(p["milestones"])
    return list(projects.values())


# 之後改成資料庫時，大概會像這樣：
#
# import sqlite3
# def get_town_detail(town_code):
#     con = sqlite3.connect("house.db")
#     row = con.execute("SELECT price, change, updated FROM town_price WHERE code=?", (town_code,)).fetchone()
#     policies = con.execute("SELECT title, desc FROM policy WHERE town_code=?", (town_code,)).fetchall()
#     ...
