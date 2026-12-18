import json
import logging
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4
from . import local_io

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Literal

ASSETS = Path(__file__).with_name("lab-assets")
SECONDARY = os.environ.get("FRAMEWEAVE_LAB_HOST","").upper()
SAMPLES = {"mountains", "sunrise"}
MODEL = "文心 Unlimited SVG"
TASK_PARAMS = json.dumps({"prompt":"实验室 · 将作品转为 SVG","model":MODEL}, ensure_ascii=False)
OUTPUTS = """ FROM media m JOIN jobs j ON j.id=m.job_id
    WHERE j.user_id=? AND m.user_id=j.user_id AND j.status='succeeded'
    AND j.trashed_at IS NULL AND m.mime IN ('image/png','image/jpeg','image/webp')"""


class Conversion(BaseModel):
    source: str = Field(max_length=64)
    live: bool = False


class Review(BaseModel):
    run: str
    stars: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=1000)


class Idea(BaseModel):
    category: Literal["新点子", "功能建议", "想试的模型"]
    note: str = Field(min_length=1, max_length=1500)


def install(app, db, user, data):
    root = data / "frameweave-lab"
    root.mkdir(exist_ok=True)
    router = APIRouter(prefix="/api/lab")
    with db() as c:
        c.executescript("""
            CREATE TABLE IF NOT EXISTS lab_runs(id TEXT PRIMARY KEY,owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,source TEXT NOT NULL,status TEXT NOT NULL,message TEXT NOT NULL,created REAL NOT NULL,cached INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS lab_runs_owner ON lab_runs(owner,created);
            CREATE INDEX IF NOT EXISTS lab_runs_queue ON lab_runs(status,created);
            CREATE TABLE IF NOT EXISTS lab_live(run TEXT PRIMARY KEY REFERENCES lab_runs(id) ON DELETE CASCADE,version TEXT NOT NULL,progress TEXT NOT NULL,svg TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lab_reviews(run TEXT PRIMARY KEY REFERENCES lab_runs(id) ON DELETE CASCADE,stars INTEGER NOT NULL,note TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lab_ideas(id TEXT PRIMARY KEY,owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,category TEXT NOT NULL,note TEXT NOT NULL,created REAL NOT NULL);
        """)
        c.execute("""INSERT INTO jobs(id,user_id,request_key,preset,params,status,created,updated,error)
            SELECT id,owner,id,?,?,CASE status WHEN 'done' THEN 'succeeded' WHEN 'running' THEN 'queued' ELSE status END,
            created,created,CASE WHEN status='failed' THEN message END FROM lab_runs WHERE cached=0
            ON CONFLICT(id) DO NOTHING""",(MODEL,TASK_PARAMS))

    @router.get("")
    def home(u=Depends(user)):
        return FileResponse(ASSETS / "lab.html", media_type="text/html")

    @router.get("/sample/{name}")
    def sample(name: str, u=Depends(user)):
        if name not in {s + ext for s in SAMPLES for ext in (".svg", ".webp")}:
            raise HTTPException(404)
        return FileResponse(ASSETS / name)

    @router.get("/works")
    def works(page: int = 1, u=Depends(user)):
        with db() as c:
            count = c.execute("SELECT COUNT(*)" + OUTPUTS, (u["id"],)).fetchone()[0]
            pages = max(1, (count+11)//12)
            offset = (max(1,min(page,pages))-1)*12
            rows = c.execute("SELECT m.id,j.params" + OUTPUTS + " ORDER BY j.created DESC,m.id LIMIT 12 OFFSET ?", (u["id"], offset)).fetchall()
        return {"pages": pages, "works": [{"id": r["id"], "title": json.loads(r["params"]).get("prompt","")[:80] or "图片作品"} for r in rows]}

    @router.post("/convert")
    def convert(body: Conversion, u=Depends(user)):
        cached = body.source in SAMPLES and not body.live
        if not cached and not (SECONDARY and os.environ.get("FRAMEWEAVE_LAB_MODEL")):
            raise HTTPException(503,"未配置 SVG 模型和绘制节点，可先使用样例预览")
        jid = uuid4().hex
        work = root / jid
        local_io.admission(256*1024**2)
        try:
            with db() as c:
                if body.source in SAMPLES:
                    src = ASSETS / (body.source + ".webp")
                else:
                    row = c.execute("SELECT m.id,m.path,m.size" + OUTPUTS + " AND m.id=?", (u["id"], body.source)).fetchone()
                    if not row:
                        raise HTTPException(404, "图片作品不存在")
                    if row["size"] > 64*1024*1024:
                        raise HTTPException(413, "请选择 64 MB 以内的图片")
                    src = Path(local_io.require(row))
                if not cached:
                    work.mkdir()
                    shutil.copyfile(src, work / "source.png")
                c.execute("BEGIN IMMEDIATE")
                if c.execute("SELECT id FROM lab_runs WHERE owner=? AND status IN ('queued','running')",(u["id"],)).fetchone():
                    raise HTTPException(409, "已有一条 SVG 转换任务正在处理")
                if not cached:
                    if c.execute("SELECT COUNT(*) FROM jobs WHERE user_id=? AND status='queued'",(u["id"],)).fetchone()[0]>=10:
                        raise HTTPException(409,"队列中已有 10 条任务，请稍后提交")
                    now=time.time()
                    c.execute("INSERT INTO jobs(id,user_id,request_key,preset,params,status,created,updated) VALUES(?,?,?,?,?,'queued',?,?)",
                              (jid,u["id"],jid,MODEL,TASK_PARAMS,now,now))
                if not cached:local_io.auxiliary(c,work / "source.png")
                c.execute("INSERT INTO lab_runs VALUES(?,?,?,?,?,?,?)", (jid,u["id"],body.source,"done" if cached else "queued","样例结果已就绪" if cached else "等待绘制节点",time.time(),int(cached)))
        except HTTPException:
            shutil.rmtree(work, ignore_errors=True)
            raise
        return {"id": jid}

    @router.get("/state")
    def state(since: str = "", u=Depends(user)):
        with db() as c:
            row = c.execute("SELECT id,source,status,message FROM lab_runs WHERE owner=? ORDER BY created DESC LIMIT 1",(u["id"],)).fetchone()
            run = dict(row) if row else None
            review = c.execute("SELECT stars,note FROM lab_reviews WHERE run=?",(run["id"],)).fetchone() if run else None
            if run and run["status"] in ("queued","running"):
                live=c.execute("SELECT version,progress,svg FROM lab_live WHERE run=?",(run["id"],)).fetchone()
                if live:
                    progress=json.loads(live["progress"])
                    run.update(status="running",message="绘制节点 正在重绘",progress=progress)
                    if live["svg"]:
                        run["frame"]=live["version"]
                        if since!=live["version"]:
                            run["svg"]=live["svg"]
                    if since==live["version"] and live["svg"]:
                        progress.pop("code",None)
        return {"logged":True,"canReadFeedback":u["role"]=="admin","run":run,"review":dict(review) if review else None}

    @router.get("/board/{jid}")
    @router.get("/result/{jid}")
    def vector(jid: str, request: Request, u=Depends(user)):
        with db() as c:
            row=c.execute("SELECT * FROM lab_runs WHERE id=? AND owner=?",(jid,u["id"])).fetchone()
            if row and "/board/" in request.url.path:
                live=c.execute("SELECT svg FROM lab_live WHERE run=?",(jid,)).fetchone()
                if live and live["svg"]:
                    return Response(live["svg"],media_type="image/svg+xml",headers={"Content-Security-Policy":"sandbox; default-src 'none'"})
        board="/board/" in request.url.path
        if not row or (not board and row["status"]!="done"):
            raise HTTPException(404)
        path = ASSETS / (row["source"]+".svg") if row["cached"] else root / jid / ("board.svg" if board else "result.svg")
        if not path.is_file():
            if local_io.ENABLED and not board and not row['cached']:
                local_io.schedule(jid)
                raise local_io.Pending()
            raise HTTPException(404)
        return FileResponse(path,media_type="image/svg+xml",filename="artwork.svg" if "download" in request.query_params else None,headers={"Content-Security-Policy":"sandbox; default-src 'none'; style-src 'unsafe-inline'"})

    @router.post("/review")
    def review(body: Review, u=Depends(user)):
        with db() as c:
            if not c.execute("SELECT id FROM lab_runs WHERE id=? AND owner=? AND status='done'",(body.run,u["id"])).fetchone():
                raise HTTPException(404)
            c.execute("INSERT INTO lab_reviews VALUES(?,?,?) ON CONFLICT(run) DO UPDATE SET stars=excluded.stars,note=excluded.note",(body.run,body.stars,body.note.strip()))
        return {"ok":True}

    @router.post("/idea")
    def idea(body: Idea, u=Depends(user)):
        if not body.note.strip():
            raise HTTPException(422,"请填写反馈内容")
        with db() as c:
            c.execute("INSERT INTO lab_ideas VALUES(?,?,?,?,?)",(uuid4().hex,u["id"],body.category,body.note.strip(),time.time()))
        return {"ok":True}

    @router.get("/feedback")
    def feedback(page: int = 1, u=Depends(user)):
        if u["role"] != "admin":
            raise HTTPException(403, "需要管理员权限")
        with db() as c:
            total = c.execute("SELECT COUNT(*) FROM lab_ideas").fetchone()[0]
            pages = max(1, (total + 9) // 10)
            page = min(max(1, page), pages)
            rows = c.execute("""
                SELECT i.category,i.note,i.created,COALESCE(NULLIF(p.real_name,''),u.name) AS author
                FROM lab_ideas i JOIN users u ON u.id=i.owner
                LEFT JOIN user_profiles p ON p.user_id=i.owner
                ORDER BY i.created DESC,i.id DESC LIMIT 10 OFFSET ?
            """, ((page-1)*10,)).fetchall()
        return {"items":[dict(row) for row in rows],"page":page,"pages":pages,"total":total}

    app.include_router(router)
    if socket.gethostname().upper()==SECONDARY and os.environ.get("FRAMEWEAVE_LAB_MODEL"):
        stop=threading.Event()
        def poll():
            while not stop.wait(4):
                try:
                    with db() as c:
                        # In the usual empty case, no cross-host wait holding the admission lock.
                        if (local_io.ENABLED and getattr(c,'dialect',None)=='postgresql'
                            and os.environ.get('COMFYLAN_PRIVATE_CHILD')!='1'
                            and not c.execute("""SELECT 1 AS possible FROM jobs WHERE preset=?
                                AND status IN ('queued','assigned','running') LIMIT 1""",(MODEL,)).fetchone()):
                            continue
                        c.execute("BEGIN IMMEDIATE")
                        row=c.execute("""SELECT j.id,j.status,j.user_id FROM jobs j WHERE j.preset=?
                            AND j.status IN ('queued','assigned','running') ORDER BY CASE WHEN j.status='queued' THEN 1 ELSE 0 END,
                            j.queue_tier,COALESCE(j.queue_order,j.created),j.created,j.id LIMIT 1""",(MODEL,)).fetchone()
                        if row and local_io.ENABLED and not (root/row["id"]/"source.png").is_file():continue
                        if row and row["status"]=="queued":
                            device=c.execute("SELECT id,enabled FROM workers WHERE name=?",(SECONDARY,)).fetchone()
                            if not device or device["enabled"] or c.execute("SELECT 1 FROM jobs WHERE worker_id=? AND status IN ('assigned','running','collecting','uncertain')",(device["id"],)).fetchone():
                                continue
                            c.execute("UPDATE jobs SET status='assigned',worker_id=?,updated=? WHERE id=?",(device["id"],time.time(),row["id"]))
                    if not row:
                        continue
                    work=root / row["id"]
                    marker=work / "finished.json"
                    if not marker.exists():
                        import sys
                        python=os.environ.get("FRAMEWEAVE_LAB_PYTHON",sys.executable)
                        env={**os.environ,"HF_HUB_OFFLINE":"1","PYTHONUTF8":"1"}
                        try:
                            with tempfile.TemporaryDirectory(prefix="frameweave-board-") as live_dir, (work / "worker.log").open("ab") as log:
                                env["LAB_LIVE_DIR"]=live_dir
                                previous=None
                                with subprocess.Popen([python,str(ASSETS / "lab-worker.py"),str(work)],env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
                                    while proc.poll() is None:
                                        snapshot=read_snapshot(Path(live_dir))
                                        with db() as c:
                                            control=c.execute("SELECT status,cancel_requested FROM jobs WHERE id=?",(row["id"],)).fetchone()
                                            if control and control["cancel_requested"]:
                                                (work / "cancel").touch()
                                                proc.kill()
                                            elif control and control["status"]=="assigned" and (work / "started").exists():
                                                now=time.time()
                                                c.execute("UPDATE jobs SET status='running',started=COALESCE(started,?),updated=? WHERE id=?",(now,now,row["id"]))
                                                c.execute("UPDATE lab_runs SET status='running',message=? WHERE id=?",("绘制节点 正在重绘",row["id"]))
                                            if snapshot and snapshot!=previous:
                                                c.execute("""INSERT INTO lab_live(run,version,progress,svg) VALUES(?,?,?,?)
                                                    ON CONFLICT(run) DO UPDATE SET version=excluded.version,progress=excluded.progress,svg=excluded.svg""",
                                                    (row["id"],uuid4().hex,*snapshot))
                                        if snapshot:
                                            previous=snapshot
                                        time.sleep(.45)
                                    code=proc.returncode
                        except OSError:
                            code=1
                        if code==75 and not (work / "cancel").exists():
                            continue
                    done,message=json.loads(marker.read_text("utf8")) if marker.exists() else (False,"副机转换进程未能完成，请重试")
                    with db() as c:
                        c.execute("BEGIN IMMEDIATE")
                        cancelled=c.execute("SELECT cancel_requested FROM jobs WHERE id=?",(row["id"],)).fetchone()[0]
                        status="cancelled" if cancelled else "succeeded" if done else "failed"
                        if cancelled:
                            message="SVG 转换已取消"
                        now=time.time()
                        c.execute("UPDATE jobs SET status=?,error=?,updated=? WHERE id=?",(status,message if status=="failed" else None,now,row["id"]))
                        c.execute("UPDATE lab_runs SET status=?,message=? WHERE id=?",("done" if status=="succeeded" else status,message,row["id"]))
                        c.execute("DELETE FROM lab_live WHERE run=?",(row["id"],))
                        if status=="succeeded":
                            path=work / "result.svg"
                            c.execute("INSERT INTO media(id,user_id,path,mime,size,job_id) VALUES(?,?,?,'image/svg+xml',?,?) ON CONFLICT(id) DO NOTHING",
                                      (row["id"],row["user_id"],str(path),path.stat().st_size,row["id"]))
                except Exception:
                    logging.exception("SVG queue poll failed")
        app.router.on_startup.append(lambda:threading.Thread(target=poll,daemon=True,name="svg-queue").start())
        app.router.on_shutdown.append(stop.set)


def read_snapshot(directory):
    # The worker replaces these files locally. Reading them across SMB can
    # return the previous version for several seconds after a rename.
    try:
        progress=(directory/"progress.json").read_text("utf8")
        board=directory/"board.svg"
        return progress,board.read_text("utf8") if board.is_file() else ""
    except OSError:
        return None
