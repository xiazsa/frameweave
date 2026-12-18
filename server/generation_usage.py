"""Meter authenticated generation requests without storing prompts, tokens, files or IPs."""
import csv
import io
import logging
import time
from datetime import date, datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Query
from fastapi.openapi.utils import get_openapi
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

SHANGHAI = timezone(timedelta(hours=8))


class UsageRecorder:
    def __init__(self, app, db):
        self.app = app
        self.db = db

    def write(self, values):
        with self.db() as c:
            c.execute("""INSERT INTO generation_calls
                (owner,kid,label,model,operation,at,code,ms,jid) VALUES(?,?,?,?,?,?,?,?,?)""", values)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            return await self.app(scope, receive, send)
        start, clock, code = time.time(), time.perf_counter(), 500
        async def observe(message):
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
            await send(message)
        try:
            await self.app(scope, receive, observe)
        finally:
            state = scope.get("state", {})
            identity = state.get("meter_identity")
            if identity:
                route = getattr(scope.get("route"), "path", "/api/v1")
                values = (*identity, state.get("meter_model",""), scope["method"]+" "+route,
                          start, code, round((time.perf_counter()-clock)*1000), state.get("meter_job"))
                try:
                    await run_in_threadpool(self.write, values)
                except Exception:
                    logging.exception("Generation usage write failed")


def install_usage(app, db, admin):
    with db() as c:
        c.executescript("""CREATE TABLE IF NOT EXISTS generation_calls(
          id INTEGER PRIMARY KEY,owner TEXT NOT NULL,kid TEXT NOT NULL,label TEXT NOT NULL,
          model TEXT NOT NULL,operation TEXT NOT NULL,at DOUBLE PRECISION NOT NULL,
          code INTEGER NOT NULL,ms INTEGER NOT NULL,jid TEXT);
          CREATE INDEX IF NOT EXISTS generation_calls_owner_time ON generation_calls(owner,at,id);
          CREATE TABLE IF NOT EXISTS generation_meter_start(id INTEGER PRIMARY KEY, at DOUBLE PRECISION NOT NULL);""")
        c.execute("INSERT INTO generation_meter_start(id,at) VALUES(1,?) ON CONFLICT(id) DO NOTHING",(time.time(),))
    app.add_middleware(UsageRecorder,db=db)

    @app.get("/api/developer/openapi.json")
    def specification(u=Depends(admin)):
        routes=[r for r in app.routes if getattr(r,"path","").startswith("/api/v1/")]
        spec=get_openapi(title="FrameWeave 生成 API",version="1.0",routes=routes)
        spec["servers"]=[{"url":"/api/lan/v1"}]
        spec["paths"]={k.removeprefix("/api/v1"):v for k,v in spec["paths"].items()}
        spec["components"]["securitySchemes"]={"PersonalKey":{"type":"http","scheme":"bearer"}}
        spec["security"]=[{"PersonalKey":[]}]
        return spec

    @app.get("/api/developer/usage")
    def usage(start:date,end:date,key:str="",model:str="",operation:str="",result:str="",
              page:int=Query(1,ge=1),export:bool=False,u=Depends(admin)):
        if end<start or (end-start).days>365 or end==date.max:
            raise HTTPException(400,"请选择 1 至 366 天的日期范围")
        def midnight(day):
            return datetime.combine(day,datetime.min.time(),tzinfo=SHANGHAI).timestamp()
        args=[u["id"],midnight(start),midnight(end+timedelta(days=1))]
        conditions=["owner=?","at>=?","at<?"]
        for col,val in (("kid",key),("model",model),("operation",operation)):
            if val:
                conditions.append(col+"=?")
                args.append("" if col=="model" and val=="(none)" else val)
        if result=="success":conditions.append("code BETWEEN 200 AND 299")
        elif result=="failure":conditions.append("(code<200 OR code>=300)")
        elif result:raise HTTPException(400,"无效结果筛选")
        src=" FROM generation_calls WHERE "+" AND ".join(conditions)
        metrics="count(*) AS calls,count(CASE WHEN code BETWEEN 200 AND 299 THEN 1 END) AS ok,avg(ms) AS avg_ms"
        fields="at,label,kid,model,operation,code,ms,jid"
        with db() as c:
            total=dict(c.execute("SELECT "+metrics+src,args).fetchone())
            if export:
                if total["calls"]>100000:raise HTTPException(400,"导出超过十万行，请缩小日期范围")
                out=io.StringIO();writer=csv.writer(out);writer.writerow(["北京时间","密钥名称","密钥 ID","模型","接口","HTTP","耗时(ms)","任务 ID"])
                for r in c.execute("SELECT "+fields+src+" ORDER BY at DESC,id DESC",args):
                    values=[datetime.fromtimestamp(r["at"],SHANGHAI).isoformat(),*[r[k] for k in fields.split(",")[1:]]]
                    writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v for v in values])
                return Response(out.getvalue().encode("utf-8-sig"),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=usage.csv"})
            def items(sql,params):return [dict(r) for r in c.execute(sql,params).fetchall()]
            groups={}
            for dim,expr in (("models","model"),("keys","kid,label"),("trend","CAST((at+28800)/86400 AS BIGINT)")):
                if dim=="trend":expr="floor((at+28800)/86400)"
                groups[dim]=items("SELECT "+(expr+" AS day" if dim=="trend" else expr)+","+metrics+src+" GROUP BY "+expr+" ORDER BY "+("day" if dim=="trend" else "calls DESC"),args)
            opts=items("SELECT kid,label FROM generation_calls WHERE owner=? GROUP BY kid,label UNION SELECT id AS kid,label FROM generation_keys WHERE user_id=?",[u["id"],u["id"]])
            return dict(total=total,**groups,options=opts,model_options=items("SELECT DISTINCT model FROM generation_calls WHERE owner=?",[u["id"]]),since=c.execute("SELECT at FROM generation_meter_start WHERE id=1").fetchone()[0],rows=items("SELECT "+fields+src+" ORDER BY at DESC,id DESC LIMIT 20 OFFSET ?",[*args,(page-1)*20]),page=page)
