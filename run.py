"""Entry point: `python run.py` -> http://127.0.0.1:8791/

If the server is already running (port busy) just open the browser and exit,
so double-clicking start.bat twice is harmless.
"""
import socket
import sys
import webbrowser

import uvicorn

from app.config import load_config

if __name__ == "__main__":
    cfg = load_config()
    host, port = cfg["host"], int(cfg["port"])
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind((host, port))
    except OSError:
        print(f"WT Camo уже запущен на http://{host}:{port}/ — открываю браузер.")
        webbrowser.open(f"http://{host}:{port}/")
        sys.exit(0)
    finally:
        probe.close()
    print(f"WT Camo: http://{host}:{port}/   (закройте это окно, чтобы остановить)")
    uvicorn.run("app.main:app", host=host, port=port, log_level="info", reload=False)
