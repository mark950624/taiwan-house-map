"""台灣房價地圖 — FastAPI 後端

啟動（在專案根目錄，也就是 run.py 所在的資料夾執行）：
    pip install -r requirements.txt
    uvicorn backend.app:app --reload      （或直接 python run.py web）
然後打開 http://127.0.0.1:8000 ，網頁和 API 都由這個伺服器提供。
API 文件：http://127.0.0.1:8000/docs
"""
import os
from typing import List

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

import config

from . import repository as repo
from .schemas import Overview, ProjectMarker, TownDetail


app = FastAPI(title="台灣房價地圖 API", version="0.1.0")

# 前後端分開部署時，用環境變數 CORS_ORIGINS 指定前端網址，例如：
#   CORS_ORIGINS=https://你的帳號.github.io
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",")],
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ---------------- 不讓搜尋引擎收錄 ----------------
# 每個回應都加上 X-Robots-Tag，網頁也有 <meta name="robots">，另外提供 /robots.txt 禁止爬取
@app.middleware("http")
async def no_index(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@app.get("/robots.txt", include_in_schema=False)
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


# ---------------- API ----------------
@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/data-version")
def data_version():
    return {"version": repo.data_version()}


@app.get("/api/overview", response_model=Overview)
def overview():
    """各縣市、各區的每坪均價（地圖上色用）"""
    return repo.get_overview()


@app.get("/api/towns/{town_code}", response_model=TownDetail)
def town_detail(town_code: str):
    """單一區的價格、政策、建案、走勢預測（右側四個框用）"""
    data = repo.get_town_detail(town_code)
    if data is None:
        raise HTTPException(status_code=404, detail="查無此區資料")
    return data


@app.get("/api/projects", response_model=List[ProjectMarker])
def projects():
    """所有建設（地圖上的建設標記用）"""
    return repo.get_projects()


# ---------------- 前端網頁 ----------------
# 只開放 frontend/ 底下前端需要的資料夾，避免把 backend/ 的程式碼也公開出去
for folder in config.FRONTEND_STATIC:
    app.mount(f"/{folder}", StaticFiles(directory=config.FRONTEND_DIR / folder), name=folder)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def index():
    return FileResponse(config.FRONTEND_INDEX)
