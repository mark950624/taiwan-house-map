"""Build one deployable release in an isolated checkout (see refresh-data.yml)."""
import csv
import hashlib
import json
import re
import shutil
import tempfile
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import config
from . import price


BASE = "https://plvr.land.moi.gov.tw/"
META = config.SITE_DATA_DIR / "price-release.json"
CSV_NAME = re.compile(r"(?:.*/)?([a-z]_lvr_land_[ab]\.csv)$", re.I)


def open_source(path):
    request = urllib.request.Request(BASE + path, headers=price.HEADERS)
    return urllib.request.urlopen(request, timeout=120, context=price.ssl_context())


def catalog():
    with open_source("DownloadSeason_ajax_list") as resp:
        page = resp.read().decode("utf-8")
    seasons = sorted(set(re.findall(r'<option\s+value="(\d{3}S[1-4])"', page)), key=price.season_order, reverse=True)
    if not seasons:
        raise ValueError("無法辨識官方季檔目錄")
    wanted = price.previous_seasons(seasons[0], price.DEFAULT_SEASONS)
    if not set(wanted).issubset(seasons):
        raise ValueError("官方目錄缺少歷史季檔")
    with open_source("DownloadHistory_ajax_list") as resp:
        history = resp.read().decode("utf-8")
    if "downloadLast" not in history:
        raise ValueError("無法辨識官方前期下載目錄")
    dates = sorted(set(re.findall(r"downloadLast\('(\d{8})'\)", history)))
    year, quarter = price.season_order(seasons[0])
    # The first ten-day release following the seasonal archive is the first of the next quarter.
    month = quarter * 3 % 12 + 1
    first = date(year + 1911 + (quarter == 4), month, 1)
    recent = [day for day in dates if day >= first.strftime("%Y%m%d")]
    expected = first
    for item in recent:
        if item != expected.strftime("%Y%m%d"):
            raise ValueError("季檔與前期檔之間缺期，保留上一次發布")
        if expected.day < 21:
            expected = expected.replace(day=expected.day + 10)
        else:
            expected = date(expected.year + (expected.month == 12), expected.month % 12 + 1, 1)
    return wanted, recent


def download(path, dest):
    with open_source(path) as response, dest.open("wb") as out:
        shutil.copyfileobj(response, out)


def signature(path):
    # ZIP timestamps change even when the government serves identical CSV contents.
    with zipfile.ZipFile(path) as archive:
        entries = sorted((m[1].lower(), i.CRC, i.file_size)
                         for i in archive.infolist() if (m := CSV_NAME.fullmatch(i.filename)))
        if not entries or not any(n.endswith("_a.csv") for n, _, _ in entries):
            raise ValueError(f"{path.name} 缺少成屋買賣 CSV")
        manifest = csv.DictReader(archive.read("manifest.csv").decode("utf-8-sig").splitlines())
        declared = {row["name"].lower() for row in manifest if CSV_NAME.fullmatch(row["name"])}
        if declared != {name for name, _, _ in entries}:
            raise ValueError(f"{path.name} 與官方檔案清單不一致")
        if archive.testzip() is not None:
            raise ValueError(f"{path.name} 未通過 ZIP 完整性檢查")
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def registration_range(path):
    with zipfile.ZipFile(path) as archive:
        description = archive.read("build_time.xml").decode("utf-8-sig")
    match = re.search(r"登記日期\s*(\d+)年(\d+)月(\d+)日\s*至\s*(\d+)年(\d+)月(\d+)日", description)
    if not match:
        raise ValueError(f"{path.name} 缺少官方登記期間")
    y, m, d, yy, mm, dd = map(int, match.groups())
    return date(y + 1911, m, d), date(yy + 1911, mm, dd)


def refresh():
    seasons, periods = catalog()
    previous = json.loads(META.read_text(encoding="utf8")) if META.exists() else {}
    config.LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=config.LOCAL_DIR) as folder:
        stage = Path(folder)
        current = stage / "current.zip"
        download("Download?type=zip&fileName=lvr_landcsv.zip", current)
        fingerprint = signature(current)
        inputs = {"seasons": seasons, "periods": periods, "current_csv": fingerprint}
        if previous.get("inputs") == inputs:
            print("官方發布與上次相同。")
            return
        archives = price.download_many(seasons)
        if {p.stem for p in archives} != {"lvr_" + season for season in seasons}:
            raise RuntimeError("歷史季檔未完整取得，本次取消發布")
        archives.sort(key=lambda p: price.season_order(p.stem))
        # Use the registration window inside each archive. The current release
        # can already be present in the history list, including a revised copy.
        latest_window = registration_range(current)
        end = registration_range(archives[-1])[1]
        for stamp in periods:
            day = stage / f"{stamp}.zip"
            download("DownloadHistory?type=history&fileName=" + stamp, day)
            signature(day)
            start, stop = registration_range(day)
            if (start, stop) == latest_window or stop <= end:
                continue
            if start != end + timedelta(days=1) or stop < start:
                raise ValueError("前期檔的實際登記期間不連續，稍後重試")
            archives.append(day)
            end = stop
        if latest_window[1] > end:
            if latest_window[0] != end + timedelta(days=1):
                raise ValueError("當期與前一檔的登記期間不連續，稍後重試")
            archives.append(current)
        old = json.loads(config.PRICE_JSON.read_text(encoding="utf8"))
        if not price.run(archives=archives):
            raise ValueError("匯入後沒有可用的住宅成交資料")
        new = json.loads(config.PRICE_JSON.read_text(encoding="utf8"))

        def cutoff(data):
            return date.fromisoformat(re.findall(r"\d{4}-\d{2}-\d{2}", data["updated"])[-1])

        if cutoff(new) < cutoff(old) or not new["towns"] or not new["counties"]:
            raise ValueError("匯入結果缺資料或截止日期倒退，取消發布")
        META.write_text(json.dumps({"inputs": inputs, "imported_at": datetime.now().astimezone().isoformat(timespec="seconds")},
                                   indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    refresh()
