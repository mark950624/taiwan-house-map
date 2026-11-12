"""一鍵啟動台灣房價地圖（前端＋後端）

在 VS Code 打開這個檔案，按右上角的 ▶（Run Python File）或按 F5 就好：
  1. 第一次執行會自動安裝需要的套件（fastapi、uvicorn）
  2. 啟動伺服器 http://127.0.0.1:8000
  3. 自動打開瀏覽器
改了程式存檔後會自動重新載入；要停止請在終端機按 Ctrl+C。
"""
import importlib.util
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = os.getenv("HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))


def ensure_packages():
    """缺少套件時自動用目前這個 Python 安裝"""
    missing = [m for m in ("fastapi", "uvicorn") if importlib.util.find_spec(m) is None]
    if not missing:
        return
    print(f"第一次執行，正在安裝套件：{', '.join(missing)} …")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "backend" / "requirements.txt")])


def port_in_use(port):
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((HOST, port)) == 0


def main():
    os.chdir(ROOT)                  # 不管從哪裡執行，都以專案資料夾為工作目錄
    sys.path.insert(0, str(ROOT))   # 讓 backend 套件找得到
    ensure_packages()

    import uvicorn

    port = PORT
    while port_in_use(port):        # 8000 被占用就自動換下一個
        port += 1
    url = f"http://{HOST}:{port}"

    print("\n" + "=" * 52)
    print(f"  網站：   {url}")
    print(f"  API 文件：{url}/docs")
    print("  停止：   在這個終端機按 Ctrl+C")
    print("=" * 52 + "\n")

    if os.getenv("OPEN_BROWSER", "1") != "0":
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()

    uvicorn.run(
        "backend.app:app",
        host=HOST,
        port=port,
        reload=True,                # 改程式存檔後自動重啟
        reload_dirs=[str(ROOT / "backend")],
        log_level="info",
    )


if __name__ == "__main__":
    main()
