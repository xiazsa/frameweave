"""Personal generation keys. Browser sessions manage keys; bearer keys only generate."""
import json
import hashlib
import secrets
import time
import uuid
from pathlib import Path

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .generation_models import PUBLIC_ID, catalog, resolve

ASSETS = Path(__file__).with_name("developer_assets")
KEY_PREFIX = "frameweave_"


class KeyLabel(BaseModel):
    expires_at: float | None = Field(default=None, allow_inf_nan=False)
    models: list[str] | None = Field(default=None, min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=64)


def install(app, db, session_user):
    from . import app as platform

    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS generation_keys (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            digest TEXT NOT NULL UNIQUE, label TEXT NOT NULL, created DOUBLE PRECISION NOT NULL)""")

        c.execute("""CREATE TABLE IF NOT EXISTS generation_key_policy (
            kid TEXT PRIMARY KEY REFERENCES generation_keys(id) ON DELETE CASCADE,
            expires_at DOUBLE PRECISION, models TEXT)""")

    def save_policy(c, kid, body, u):
        if body.expires_at is not None and body.expires_at <= time.time():
            raise HTTPException(422, "到期时间须晚于当前时间")
        allowed = None
        if body.models is not None:
            allowed = sorted(set(body.models))
            visible = {m["id"] for m in catalog(platform.presets(u))}
            if not set(allowed) <= visible:
                raise HTTPException(422, "权限包含当前账号不可用的模型")
        c.execute("""INSERT INTO generation_key_policy(kid,expires_at,models) VALUES(?,?,?)
            ON CONFLICT(kid) DO UPDATE SET expires_at=excluded.expires_at,models=excluded.models""",
            (kid, body.expires_at, json.dumps(allowed) if allowed is not None else None))

    def require_model(u, preset):
        allowed = u["key_models"]
        if allowed is not None and PUBLIC_ID.get(preset,preset) not in allowed:
            raise HTTPException(403, "此密钥未获该模型授权")

    def bearer(request: Request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.startswith(KEY_PREFIX) or len(token) != len(KEY_PREFIX) + 43:
            raise HTTPException(401, "需要个人生成密钥")
        digest = hashlib.sha256(token.encode()).hexdigest()
        with db() as c:
            row = c.execute("""SELECT u.*,k.id AS meter_id,k.label AS meter_label,p.expires_at,p.models AS key_models FROM generation_keys k JOIN users u ON u.id=k.user_id
                LEFT JOIN generation_key_policy p ON p.kid=k.id WHERE k.digest=?""", (digest,)).fetchone()
        if not row:
            raise HTTPException(401, "密钥无效或已撤销")
        if row["expires_at"] is not None and row["expires_at"] <= time.time():
            raise HTTPException(401, "密钥已到期")
        user = platform.public_user(dict(row))
        if user["requires_name"] or user["requires_password_change"]:
            raise HTTPException(403, "请先登录平台，完成密码和姓名设置")
        request.state.meter_identity = (user["id"],row["meter_id"],row["meter_label"])
        user["key_models"] = None if row["key_models"] is None else set(json.loads(row["key_models"]))
        return user

    @app.get("/api/developer")
    def portal(u=Depends(session_user)):
        return FileResponse(ASSETS / "portal.html", media_type="text/html")

    @app.get("/api/developer/guide")
    def guide(u=Depends(session_user)):
        return FileResponse(ASSETS / "guide.md", media_type="text/plain; charset=utf-8")

    @app.get("/api/developer/skill")
    def skill(u=Depends(session_user)):
        import io
        import zipfile
        from fastapi.responses import Response
        bundle = io.BytesIO()
        skill = """---
name: frameweave-generate
description: Submit and track authorized image or video generation jobs on a configured FrameWeave instance.
---

Read references/guide.md. Confirm the deployment URL, requested model, and any paid generation before submitting. Read FRAMEWEAVE_API_KEY from the environment at runtime. Never print or store the key. Reuse the same idempotency key when checking an ambiguous request.
"""
        with zipfile.ZipFile(bundle, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('frameweave-generate/SKILL.md', skill)
            archive.write(ASSETS / 'guide.md', 'frameweave-generate/references/guide.md')
        return Response(bundle.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="frameweave-generate.zip"',
            "Cache-Control": "no-store",
        })

    @app.get("/api/developer/keys")
    def keys(u=Depends(session_user)):
        with db() as c:
            rows = c.execute("""SELECT k.id,k.label,k.created,p.expires_at,p.models FROM generation_keys k
                LEFT JOIN generation_key_policy p ON p.kid=k.id WHERE k.user_id=? ORDER BY k.created DESC""", (u["id"],))
            return [{**dict(r), "models": json.loads(r["models"]) if r["models"] else None} for r in rows]

    @app.post("/api/developer/keys", status_code=201)
    def issue(body: KeyLabel, u=Depends(session_user)):
        token = KEY_PREFIX + secrets.token_urlsafe(32)
        kid = uuid.uuid4().hex
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT count(*) FROM generation_keys WHERE user_id=?", (u["id"],)).fetchone()[0] >= 20:
                raise HTTPException(409, "请先撤销不再使用的密钥")
            c.execute("INSERT INTO generation_keys VALUES(?,?,?,?,?)",
                      (kid, u["id"], hashlib.sha256(token.encode()).hexdigest(), body.label, time.time()))
            save_policy(c, kid, body, u)
        return {"id": kid, "key": token}

    @app.put("/api/developer/keys/{kid}")
    def update_key(kid: str, body: KeyLabel, u=Depends(session_user)):
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT id FROM generation_keys WHERE id=? AND user_id=?", (kid,u["id"])).fetchone():
                raise HTTPException(404, "密钥不存在")
            c.execute("UPDATE generation_keys SET label=? WHERE id=?", (body.label,kid))
            save_policy(c,kid,body,u)
        return {"ok": True}

    @app.delete("/api/developer/keys/{kid}")
    def revoke(kid: str, u=Depends(session_user)):
        with db() as c:
            c.execute("DELETE FROM generation_keys WHERE id=? AND user_id=?", (kid, u["id"]))
        return {"ok": True}

    @app.get("/api/developer/models")
    def developer_models(u=Depends(session_user)):
        return catalog(platform.presets(u))

    @app.get("/api/v1/models")
    def models(u=Depends(bearer)):
        return [m for m in catalog(platform.presets(u)) if u["key_models"] is None or m["id"] in u["key_models"]]

    @app.post("/api/v1/jobs")
    def submit(body: platform.JobIn, request: Request, u=Depends(bearer)):
        request.state.meter_model = PUBLIC_ID.get(body.preset, body.preset[:160])
        require_model(u, body.preset)
        result = platform.submit(resolve(body, platform.presets(u), platform), u)
        request.state.meter_job = result["id"]
        return result

    @app.get("/api/v1/jobs/{jid}")
    def status(jid: str, request: Request, u=Depends(bearer)):
        with db() as c:
            row = c.execute("SELECT id,preset,status,error,created,started,updated FROM jobs WHERE id=? AND user_id=? AND trashed_at IS NULL", (jid,u["id"])).fetchone()
            if not row:
                raise HTTPException(404, "任务不存在")
            request.state.meter_job = jid
            request.state.meter_model = PUBLIC_ID.get(row["preset"], row["preset"])
            require_model(u, row["preset"])
            outputs = c.execute("SELECT id,mime,size FROM media WHERE job_id=? AND user_id=? ORDER BY id", (jid,u["id"])).fetchall()
            return {**dict(row), "preset": request.state.meter_model, "outputs": [dict(r) for r in outputs]}

    @app.get("/api/v1/media/{mid}")
    def download(mid: str, request: Request, u=Depends(bearer)):
        with db() as c:
            job = c.execute("SELECT j.id,j.preset FROM media m JOIN jobs j ON j.id=m.job_id WHERE m.id=? AND m.user_id=? AND j.user_id=?", (mid,u["id"],u["id"])).fetchone()
        if not job and u["key_models"] is not None:
            raise HTTPException(404, "未找到模型生成的成品")
        if job:
            require_model(u, job["preset"])
            request.state.meter_model = PUBLIC_ID.get(job["preset"], job["preset"])
            request.state.meter_job = job["id"]
        return platform.media(mid, u)

    @app.post("/api/v1/uploads/{kind}")
    async def upload(kind: str, file: UploadFile = File(...), start: float = Form(0), seconds: float = Form(5), u=Depends(bearer)):
        if u["key_models"] is not None:
            capabilities = [cap for m in models(u) for cap in m["capabilities"]]
            accepts = any(cap["input_modes"] for cap in capabilities) if kind == "image" else any(
                cap["kind"] == "video2video" for cap in capabilities)
            if kind in ("image","video","audio") and not accepts:
                raise HTTPException(403, "授权模型不支持此类参考素材")
        if kind == "image":
            result = await platform.upload(file,u)
        elif kind == "video":
            result = await platform.upload_video(file,start,seconds,u)
        elif kind == "audio":
            result = await platform.upload_audio(file,start,seconds,u)
        else:
            raise HTTPException(404, "素材类型应为 image、video 或 audio")
        return {k:v for k,v in result.items() if k != "url"}

    from .generation_usage import install_usage
    install_usage(app, db, session_user)
