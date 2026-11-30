"""台灣房價地圖：一鍵啟動

在 VS Code 打開這個檔案，按右上角的 ▶（Run Python File），會問你要做什麼：
  1. 啟動網站       開伺服器 http://127.0.0.1:8000 並打開瀏覽器（改後端程式存檔會自動重新載入）
  2. 更新房價資料   下載實價登錄 → 去重 → 輸出 CSV → 更新網站資料（詳見 pipeline/price.py）
  3. 更新政策與建設 抓新聞 → 本機 Ollama 判讀 → 更新 backend/data/events.csv（詳見 pipeline/events.py）
第一次執行會自動安裝需要的套件（requirements.txt）。

也可以在終端機直接指定：
  python run.py web               啟動網站
  python run.py price             更新房價資料（最近 20 季）
  python run.py price --latest 8  其他參數同 pipeline/price.py
  python run.py events            更新政策與建設（參數同 pipeline/events.py，例如 --days 90）
  python run.py events --backfill 回補 2020 年以後的地方政策（只需跑一次）
"""
import importlib.util
import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))


def ensure_packages():
    """缺少套件時，自動用目前這個 Python 安裝 requirements.txt"""
    missing = [m for m in ("fastapi", "uvicorn", "truststore", "numpy") if importlib.util.find_spec(m) is None]
    if missing:
        print(f"第一次執行，正在安裝套件：{', '.join(missing)} …")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])


def start_web():
    import uvicorn

    port = PORT
    while True:                                  # 8000 被占用就自動換下一個
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex((HOST, port)) != 0:
                break
        port += 1
    url = f"http://{HOST}:{port}"
    print("\n" + "=" * 52)
    print(f"  網站：    {url}")
    print(f"  API 文件：{url}/docs")
    print("  停止：    在這個終端機按 Ctrl+C")
    print("=" * 52 + "\n")
    if os.getenv("OPEN_BROWSER", "1") != "0":
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run("backend.app:app", host=HOST, port=port, reload=True,
                reload_dirs=[str(ROOT / "backend"), str(ROOT / "frontend")], log_level="info")


def start_price(argv):
    from pipeline import price
    price.main(argv)


def start_events(argv):
    from pipeline import events
    import config
    from backend.ledger import record
    before = config.EVENTS_CSV.read_bytes() if config.EVENTS_CSV.exists() else None
    events.main(argv)
    if config.EVENTS_CSV.exists() and config.EVENTS_CSV.read_bytes() != before:
        record()


def main():
    os.chdir(ROOT)                  # 不管從哪裡執行，都以專案資料夾為工作目錄
    sys.path.insert(0, str(ROOT))
    ensure_packages()

    args = sys.argv[1:]
    choice = args[0] if args else ""
    if choice not in ("web", "price", "events"):
        print("台灣房價地圖\n  1. 啟動網站\n  2. 更新房價資料（下載實價登錄最近 5 年）\n"
              "  3. 更新政策與建設（新聞 + Ollama）")
        choice = {"1": "web", "2": "price", "3": "events"}.get(input("請輸入 1、2 或 3，直接按 Enter = 1：").strip() or "1")
        if not choice:
            sys.exit("看不懂的選項，請重新執行。")
        args = [choice]

    if choice == "web":
        start_web()
    elif choice == "events":
        start_events(args[1:])
    else:
        start_price(args[1:])


if __name__ == "__main__":
    main()
