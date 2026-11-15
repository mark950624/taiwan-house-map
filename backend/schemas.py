"""API 回傳格式（Pydantic 模型）。前端 js/api.js 依這些欄位讀資料，詳見 docs/API.md。"""
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class PriceSummary(BaseModel):
    price: Optional[float] = Field(None, description="每坪均價（萬元）")
    change: Optional[float] = Field(None, description="近一年漲跌幅（%）")
    count: Optional[int] = Field(None, description="計算均價用的成交筆數")


class Overview(BaseModel):
    """GET /api/overview：地圖上色用，key 是內政部代碼"""
    counties: Dict[str, PriceSummary] = Field(default_factory=dict, description="key = COUNTYCODE，例如 64000")
    towns: Dict[str, PriceSummary] = Field(default_factory=dict, description="key = TOWNCODE，例如 64000060")
    updated: Optional[str] = Field(None, description="資料時間，例如 2026 Q3")


class Policy(BaseModel):
    title: str
    desc: Optional[str] = None


class Project(BaseModel):
    name: str
    desc: Optional[str] = None


class Forecast(BaseModel):
    label: Optional[str] = Field(None, description="標題列的摘要，例如「看漲 +3%」")
    text: Optional[str] = Field(None, description="說明文字")
    history: List[float] = Field(default_factory=list, description="歷史每坪均價（依時間排序）")
    predict: List[float] = Field(default_factory=list, description="預測值，接在 history 後面，畫成虛線")


class TownDetail(PriceSummary):
    """GET /api/towns/{town_code}：右側四個框用"""
    code: str
    updated: Optional[str] = None
    policies: List[Policy] = Field(default_factory=list)
    projects: List[Project] = Field(default_factory=list)
    forecast: Optional[Forecast] = None
