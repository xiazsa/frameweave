import json
import runpy
import threading
import os
import time
import socket
import sys
import traceback
import urllib.request
from pathlib import Path

if socket.gethostname().upper() != os.environ.get("FRAMEWEAVE_LAB_HOST","").upper():
    raise SystemExit("SVG conversion requires the secondary worker")
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from server.shared_capacity import acquire

work = Path(sys.argv[1])
slot = acquire("gpu", 1)
if slot is None:
    raise SystemExit(75)
with slot:
    local = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with local.open("http://127.0.0.1:8188/queue",timeout=4) as response:
            queue = json.load(response)
        if queue["queue_running"] or queue["queue_pending"]:
            raise SystemExit(75)
    except OSError:
        raise SystemExit(75)
    marker = work / "finished.json"
    if not marker.exists():
        def watch_cancel():
            while True:
                if (work / "cancel").exists():
                    os._exit(2)
                time.sleep(1)
        threading.Thread(target=watch_cancel,daemon=True).start()
        (work / "started").touch()
        try:
            runpy.run_path(str(Path(__file__).with_name("lab-convert.py")),run_name="__main__")
            result = [True,(work / "message.txt").read_text("utf8") or "SVG 重绘已完成"]
        except Exception:
            traceback.print_exc()
            result = [False,"副机未能生成有效 SVG，请重试或更换图片"]
        tmp = work / "finished.tmp"
        tmp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf8")
        tmp.replace(marker)
