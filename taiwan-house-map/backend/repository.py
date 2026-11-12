"""資料存取層

API 只透過這裡的函式拿資料。目前先讀 sample_data.json（示範用的假資料），
之後接上真正的資料庫（SQLite / PostgreSQL）或你的爬蟲、預測模型結果時，
只要改這個檔案裡的函式，app.py 和前端都不用動。
"""
import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

SAMPLE_FILE = Path(__file__).with_name("sample_data.json")


@lru_cache(maxsize=1)
def _load_sample() -> dict:
    with SAMPLE_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def get_overview() -> dict:
    """回傳各縣市、各區的每坪均價與漲跌（只要地圖上色需要的欄位）"""
    data = _load_sample()
    return {
        "counties": data.get("counties", {}),
        "towns": {
            code: {"price": t.get("price"), "change": t.get("change")}
            for code, t in data.get("towns", {}).items()
            if not t.get("demo")  # 示範資料不拿來幫地圖上色
        },
        "updated": data.get("updated"),
    }


def get_town_detail(town_code: str) -> Optional[dict]:
    """回傳單一區的完整資料；沒有這一區就回傳 None（API 會回 404）"""
    town = _load_sample().get("towns", {}).get(town_code)
    if town is None:
        return None
    return {"code": town_code, **town}


# 之後改成資料庫時，大概會像這樣：
#
# import sqlite3
# def get_town_detail(town_code):
#     con = sqlite3.connect("house.db")
#     row = con.execute("SELECT price, change, updated FROM town_price WHERE code=?", (town_code,)).fetchone()
#     policies = con.execute("SELECT title, desc FROM policy WHERE town_code=?", (town_code,)).fetchall()
#     ...
