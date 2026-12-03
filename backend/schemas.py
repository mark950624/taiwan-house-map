"""API 回傳格式（Pydantic 模型）。前端 js/api.js 依這些欄位讀資料，詳見 docs/API.md。"""
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field


class PriceSummary(BaseModel):
    price: Optional[float] = Field(None, description="近十二個月每坪成交中位數（萬元）")
    mean: Optional[float] = Field(None, description="同批成交的每坪單價算術平均數（萬元）")
    change: Optional[float] = Field(None, description="近一年漲跌幅（%）")
    count: Optional[int] = Field(None, description="計算中位數與平均數用的成交筆數")


class Overview(BaseModel):
    version: str = ""
    price_imported_at: Optional[str] = None
    coverage_changes: Optional[dict] = None
    quarterly: Dict[str, List[Tuple[str, float, int]]] = Field(default_factory=dict)
    ridge: dict = Field(default_factory=dict)
    tracking: dict = Field(default_factory=dict)
    """GET /api/overview：地圖上色用，key 是內政部代碼"""
    counties: Dict[str, PriceSummary] = Field(default_factory=dict, description="key = COUNTYCODE，例如 64000")
    towns: Dict[str, PriceSummary] = Field(default_factory=dict, description="key = TOWNCODE，例如 64000060")
    updated: Optional[str] = Field(None, description="資料時間，例如 2026 Q3")


class Policy(BaseModel):
    """政策或事件（events.csv 類型＝政策／事件）"""
    title: str
    desc: Optional[str] = None
    kind: Optional[str] = Field(None, description="政策 / 事件")
    date: Optional[str] = Field(None, description="YYYY-MM-DD、YYYY-MM 或 YYYY")
    date_type: Optional[str] = None
    direction: Optional[str] = Field(None, description="抑制 / 支撐 / 利多 / 利空 / 中性")
    category: Optional[str] = None
    issuer: Optional[str] = None
    scope: Optional[str] = Field(None, description="全國 / 全市 / 本區")
    origin: Optional[str] = Field(None, description="人工 / 官方 / 新聞")
    source: Optional[str] = None


class Milestone(BaseModel):
    label: str = ""
    date: Optional[str] = None
    status: Optional[str] = Field(None, description="已完成 / 預計")
    origin: Optional[str] = None


class Project(BaseModel):
    """建設（events.csv 類型＝建設，同編號的多列合成一案）"""
    name: str
    desc: Optional[str] = None
    type: Optional[str] = Field(None, description="捷運 / 高鐵 / 鐵路 / 道路 / 產業 / 重劃區 / 都更")
    direction: Optional[str] = None
    scope: Optional[str] = Field(None, description="本區 / 全市")
    source: Optional[str] = None
    milestones: List[Milestone] = Field(default_factory=list)


class HistoricalCheck(BaseModel):
    quarter: str
    estimate: float
    actual: float


class Forecast(BaseModel):
    selection_count: int = 0
    selection_mae: Optional[float] = None
    selection_baseline: Optional[float] = None
    radius: Optional[float] = None
    covered: int = 0
    trials: int = 0
    latest_check: Optional[HistoricalCheck] = None
    trend_estimate: Optional[float] = None
    event_basis: List[str] = Field(default_factory=list)
    cutoff: Optional[str] = None
    target: Optional[str] = None
    tested: int = 0
    adjusted: int = 0
    mae: List[float] = Field(default_factory=list)
    comparisons: List[str] = Field(default_factory=list)
    label: Optional[str] = Field(None, description="標題列的摘要，例如「看漲 +3%」")
    text: Optional[str] = Field(None, description="說明文字")
    history: List[float] = Field(default_factory=list, description="歷史每坪均價（依時間排序）")
    predict: List[float] = Field(default_factory=list, description="預測值，接在 history 後面，畫成虛線")


class PresaleProject(BaseModel):
    """實價登錄預售屋整理出的新建案"""
    name: str
    road: Optional[str] = None
    first: Optional[str] = Field(None, description="第一筆簽約日（約等於開賣）")
    last: Optional[str] = None
    units: int = 0
    price: Optional[float] = Field(None, description="每坪單價中位數（萬元，扣車位）")
    type: Optional[str] = None
    floors: Optional[int] = None
    before_window: bool = Field(False, description="資料期間開始前就在賣（實際開賣可能更早）")


# 每季價格：["2024Q1", 每坪中位數（萬元）, 成交筆數]
QuarterPoint = Tuple[str, float, int]


class PeerSeries(BaseModel):
    name: str
    history: List[QuarterPoint]


class TownDetail(PriceSummary):
    quarter_counts: Optional[Dict[str, Tuple[int,int]]] = None
    ridge: Optional[dict] = None
    tracking: List[dict] = Field(default_factory=list)
    peers: Dict[str, PeerSeries] = Field(default_factory=dict)
    """GET /api/towns/{town_code}：右側四個框用"""
    code: str
    updated: Optional[str] = None
    county_name: Optional[str] = None
    history: List[QuarterPoint] = Field(default_factory=list, description="這一區每季的每坪中位數")
    county_history: List[QuarterPoint] = Field(default_factory=list, description="所屬縣市每季的每坪中位數")
    presale: List[PresaleProject] = Field(default_factory=list, description="這一區的預售屋新建案，新的在前")
    policies: List[Policy] = Field(default_factory=list)
    projects: List[Project] = Field(default_factory=list)
    forecast: Optional[Forecast] = None


class ProjectMarker(Project):
    """GET /api/projects：地圖上的建設標記"""
    id: str
    towns: List[str] = Field(default_factory=list, description="經過的 TOWNCODE，依順序")
    counties: List[str] = Field(default_factory=list, description="只標到縣市層級的 COUNTYCODE")
    coords: List[List[Tuple[float, float]]] = Field(default_factory=list,
        description="實際位置（已換成地圖座標）；點狀建設一個點，路線一段或多段折線。空的就退回用行政區位置")
    done: bool = Field(False, description="已全部完工／通車（地圖上不顯示）")
