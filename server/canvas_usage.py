"""Administrator report and daily counters for canvas usage."""
from datetime import date, datetime, timedelta, timezone
from html import escape
from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse

LOCAL = timezone(timedelta(hours=8))

def install(app, db, admin):
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS canvas_usage_daily(
            day TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            opens INTEGER NOT NULL, saves INTEGER NOT NULL, last_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY(day,user_id))""")

    @app.get('/api/admin/canvas-usage', response_class=HTMLResponse)
    def report(start: date | None = None, end: date | None = None, u=Depends(admin)):
        today = datetime.now(LOCAL).date()
        start, end = start or today-timedelta(days=6), end or today
        if end < start:
            raise HTTPException(400,'结束日期不能早于开始日期')
        with db() as c:
            rows = c.execute("""SELECT u.name,p.real_name,COALESCE(a.opens,0) opens,
                COALESCE(a.saves,0) saves,a.last_at,COALESCE(j.projects,0) projects
                FROM users u LEFT JOIN user_profiles p ON p.user_id=u.id
                LEFT JOIN (SELECT user_id,SUM(opens) opens,SUM(saves) saves,MAX(last_at) last_at
                    FROM canvas_usage_daily WHERE day BETWEEN ? AND ? GROUP BY user_id) a ON a.user_id=u.id
                LEFT JOIN (SELECT user_id,COUNT(*) projects FROM canvas_projects
                    WHERE deleted IS NULL GROUP BY user_id) j ON j.user_id=u.id
                ORDER BY COALESCE(a.last_at,0) DESC,COALESCE(j.projects,0) DESC,u.name""",
                (start.isoformat(), end.isoformat())).fetchall()
        body = []
        for r in rows:
            last = datetime.fromtimestamp(r['last_at'],LOCAL).strftime('%m-%d %H:%M') if r['last_at'] else '—'
            body.append(f"<tr><td>{escape(r['real_name'] or '—')}</td><td>{escape(r['name'])}</td>"
                        f"<td>{r['opens']}</td><td>{r['saves']}</td><td>{r['projects']}</td><td>{last}</td></tr>")
        return HTMLResponse(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>无限画布使用统计</title>
<style>*{{box-sizing:border-box}}body{{margin:0;background:#f5f5f4;color:#1c1917;font:15px/1.6 system-ui,sans-serif}}main{{max-width:1100px;margin:auto;padding:28px 18px}}a{{color:#45650f}}form,section{{background:white;padding:16px;border:1px solid #dedbd7;border-radius:12px;margin:16px 0}}form{{display:flex;align-items:center;flex-wrap:wrap;gap:14px}}input,button{{font:inherit;padding:6px;border:1px solid #dedbd7;border-radius:6px}}button{{background:#bef264;cursor:pointer}}section{{overflow:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap}}th,td{{text-align:left;padding:8px;border-bottom:1px solid #dedbd7}}</style>
<main><a href="/api/lan/developer">返回开发者中心</a><h1>无限画布使用统计</h1>
<form><label>开始日期 <input type="date" name="start" value="{start}" required></label><label>结束日期 <input type="date" name="end" value="{end}" required></label><button>查询</button></form>
<p>北京时间。浏览器进入或刷新画布计一次打开，服务器成功保存项目计一次保存，含自动保存。打开与保存从统计上线起记录。项目数为当前未移入回收站的项目总数。</p>
<section><table><thead><tr><th>姓名</th><th>账号</th><th>打开次数</th><th>保存次数</th><th>当前项目</th><th>区间内最近使用</th></tr></thead><tbody>{''.join(body)}</tbody></table></section></main></html>""",headers={'Cache-Control':'no-store'})

def record(c, uid, now, *, opened=False):
    day = datetime.fromtimestamp(now,LOCAL).date().isoformat()
    c.execute("""INSERT INTO canvas_usage_daily(day,user_id,opens,saves,last_at) VALUES(?,?,?,?,?)
        ON CONFLICT(day,user_id) DO UPDATE SET opens=canvas_usage_daily.opens+excluded.opens,
        saves=canvas_usage_daily.saves+excluded.saves,last_at=CASE WHEN excluded.last_at>canvas_usage_daily.last_at
        THEN excluded.last_at ELSE canvas_usage_daily.last_at END""",(day,uid,int(opened),int(not opened),now))
