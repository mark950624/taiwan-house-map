"""Record immutable local releases and reconcile them with later quarterly data."""
import calendar
import gzip
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from .analysis import forecast
from . import repository as repo

DB = config.SITE_DATA_DIR / "forecast_history.sqlite3"
TAIPEI = timezone(timedelta(hours=8))


def current_quarter(day):
    return f"{day.year}Q{(day.month-1)//3+1}"


def record():
    now = datetime.now(TAIPEI)
    today_q = current_quarter(now)
    price = config.PRICE_JSON.read_bytes()
    events = config.EVENTS_CSV.read_bytes()
    model = Path(__file__).with_name("analysis.py").read_bytes()
    from .ridge import report
    ridge_code = Path(__file__).with_name("ridge.py").read_bytes()
    version = hashlib.sha256(price + events + model + ridge_code).hexdigest()
    data = json.loads(price)
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", data.get("updated", ""))
    end = dates[-1] if dates else ""
    with closing(sqlite3.connect(DB, timeout=30)) as db, db:
        db.executescript("""
          CREATE TABLE IF NOT EXISTS releases(id TEXT PRIMARY KEY, created TEXT, prices BLOB, events BLOB, model BLOB);
          CREATE TABLE IF NOT EXISTS estimates(release TEXT, town TEXT, cutoff TEXT, target TEXT,
              timing TEXT, baseline REAL, estimate REAL, actual REAL, settled TEXT, PRIMARY KEY(release,town));
          CREATE TABLE IF NOT EXISTS ridge_releases(release TEXT PRIMARY KEY, model BLOB NOT NULL);
          CREATE TABLE IF NOT EXISTS ridge_estimates(release TEXT,town TEXT,estimate REAL NOT NULL,
              PRIMARY KEY(release,town));
          CREATE TABLE IF NOT EXISTS settlement_updates(release TEXT,town TEXT,target TEXT,versions INTEGER,
              PRIMARY KEY(release,town,target));
          CREATE INDEX IF NOT EXISTS by_town ON estimates(town,target);
        """)
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM releases WHERE id=?", (version,)).fetchone():
            return
        db.execute("INSERT INTO releases VALUES(?,?,?,?,?)",
                   (version, now.isoformat(timespec="seconds"), *(gzip.compress(b,mtime=0) for b in (price,events,model))))
        db.execute("INSERT INTO ridge_releases VALUES(?,?)",(version,gzip.compress(ridge_code,mtime=0)))
        ridge_towns = report()[1]
        stamp = config.PRICE_JSON.stat().st_mtime_ns
        repo._events()
        for code,town in data["towns"].items():
            for q,actual,n in town.get("history", []):
                year, season = q.split("Q")
                month = int(season)*3
                quarter_end = f"{year}-{month:02}-{calendar.monthrange(int(year),month)[1]}"
                if n >= 3 and q < today_q and end >= quarter_end:
                    changed = db.execute("""UPDATE estimates SET actual=?,settled=? WHERE town=? AND target=?
                               AND actual IS NULL""",(actual,now.date().isoformat(),code,q)).rowcount
                    if changed:
                        db.execute("INSERT INTO settlement_updates VALUES(?,?,?,?)",(version,code,q,changed))
            fc = forecast(code,town,stamp,repo._events_cache["mtime"])
            if fc:
                target = fc["target"].replace(" ","")
                timing = "季前" if target>today_q else "季中" if target==today_q else "季後"
                ridge = ridge_towns.get(code) or {}
                if ridge.get("target") == fc["target"] and ridge.get("estimate") is not None:
                    db.execute("INSERT INTO ridge_estimates VALUES(?,?,?)",(version,code,ridge["estimate"]))
                db.execute("INSERT INTO estimates VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                           (version,code,fc["cutoff"],target,timing, town["history"][-1][1],fc["predict"][0]))


def history(code=None):
    if not DB.exists():
        return [] if code else {}
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        if code:
            has_ridge = db.execute("SELECT 1 FROM sqlite_master WHERE name='ridge_estimates'").fetchone()
            ridge_column = "r.estimate" if has_ridge else "NULL"
            join = "LEFT JOIN ridge_estimates r ON r.release=e.release AND r.town=e.town" if has_ridge else ""
            return [dict(row) for row in db.execute(f"""
                SELECT substr(created,1,10) AS published,e.cutoff,e.target,e.timing,e.baseline,e.estimate,
                       e.actual,e.settled,{ridge_column} AS ridge
                FROM estimates e JOIN releases ON releases.id=e.release {join}
                WHERE e.town=? ORDER BY created DESC, releases.rowid DESC
                """,(code,))]
        latest = db.execute("SELECT id,created FROM releases ORDER BY created DESC LIMIT 1").fetchone()
        if not latest:
            return {}
        q = current_quarter(datetime.now(TAIPEI))
        counts = db.execute("""SELECT count(*),sum(target<?),sum(target=?),sum(target>?) FROM estimates
                             WHERE release=?""",(q,q,q,latest["id"])).fetchone()
        has_updates = db.execute("SELECT 1 FROM sqlite_master WHERE name='settlement_updates'").fetchone()
        settled = [dict(row) for row in db.execute(
            "SELECT town,target,versions FROM settlement_updates WHERE release=? ORDER BY target,town",
            (latest["id"],))] if has_updates else []
        return dict(settlement_updates=settled,published=latest["created"][:10],total=counts[0],past=counts[1] or 0,
                    current=counts[2] or 0,future=counts[3] or 0)


if __name__ == "__main__":
    record()
