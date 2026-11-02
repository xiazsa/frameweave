"""Local administrator recovery tools; does not kill GPU jobs or erase history."""
import argparse,getpass
from .app import db,password
p=argparse.ArgumentParser();p.add_argument('action',choices=['reset-password','resolve-job']);p.add_argument('target');p.add_argument('--confirmed-engine-stopped',action='store_true');a=p.parse_args()
with db() as c:
    if a.action=='reset-password':
        if not c.execute('SELECT 1 FROM users WHERE name=?',(a.target,)).fetchone():raise SystemExit('Account not found')
        new=getpass.getpass('New password (10+ chars): ')
        if len(new)<10 or new!=getpass.getpass('Repeat: '):raise SystemExit('Password validation failed')
        c.execute('UPDATE users SET password=? WHERE name=?',(password(new),a.target))
        c.execute('DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE name=?)',(a.target,))
    else:
        if not a.confirmed_engine_stopped:raise SystemExit('First confirm the original ComfyUI job is no longer running. Then pass --confirmed-engine-stopped.')
        j=c.execute('SELECT * FROM jobs WHERE id=?',(a.target,)).fetchone()
        if not j or j['status']!='uncertain':raise SystemExit('Only uncertain jobs can be resolved')
        c.execute("UPDATE jobs SET status='failed',error='管理员已核对并结束不确定任务；未自动重跑' WHERE id=?",(a.target,))
print('Done')
