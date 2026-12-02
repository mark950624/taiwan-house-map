"""Check the files that the web service will actually serve before publishing."""
import sqlite3

from backend import repository
from backend.ledger import DB
from backend.schemas import Overview, ProjectMarker, TownDetail


def verify():
    overview = Overview(**repository.get_overview())
    if not overview.quarterly or not overview.ridge.get("scores") or not overview.tracking.get("published"):
        raise ValueError("季度資料、模型回測或預估紀錄不完整")
    for project in repository.get_projects():
        ProjectMarker(**project)
    active = max(overview.towns, key=lambda code: overview.towns[code].count or 0)
    TownDetail(**repository.get_town_detail(active))
    with sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite 預估紀錄完整性檢查失敗")


if __name__ == "__main__":
    verify()
