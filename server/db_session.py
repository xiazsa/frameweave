"""Short idle connection cache for the fenced writer. Session-lock owners are never cached.
Ordinary transactions are never replayed. Only the fixed, read-only ownership check can
reopen a dead idle connection once. Never share authentication decisions between requests.
"""
import threading,time,os
from collections import deque
from psycopg.pq import TransactionStatus
import psycopg
from psycopg.rows import dict_row
from . import local_io

_guard=threading.Lock()
_idle=deque()
_limit=12
def _cached(dsn,schema):
    if schema!='public' or not local_io.NODE:raise ValueError('production schema required')
    while True:
        with _guard:
            item=_idle.pop() if _idle else None
        if item is None:return None
        previous,until,conn=item
        if previous!=dsn or until<time.monotonic() or conn.closed or conn.autocommit or conn.info.transaction_status!=TransactionStatus.IDLE:
            conn.close()
            continue
        return conn

def borrow(dsn,schema,open_writer):
    while (conn:=_cached(dsn,schema)) is not None:
        try:
            # A recycled connection must still be attached to a writable server.
            if conn.execute("select not pg_is_in_recovery() AND current_setting('transaction_read_only')='off' as ok").fetchone()['ok']:
                return conn
        except (psycopg.Error,OSError):pass
        conn.close()
    return _open(dsn,open_writer)

def _open(dsn,open_writer):
    return open_writer(dsn,row_factory=dict_row,connect_timeout=4,target_session_attrs='read-write',keepalives=1,
        keepalives_idle=5,keepalives_interval=3,keepalives_count=3,tcp_user_timeout=15000,
        application_name='frameweave-local/'+local_io.NODE,
        options='-c search_path=public -c lock_timeout=20000 -c frameweave.storage_node='+local_io.NODE)
def give_back(dsn,conn,reuse):
    if reuse and not conn.closed and not conn.autocommit and conn.info.transaction_status==TransactionStatus.IDLE:
        with _guard:
            if len(_idle)<_limit:
                _idle.append((dsn,time.monotonic()+45,conn))
                return
    conn.close()

# All identity and ACL checks still run for each GET. The media join cannot return
# a record owned by another user, even for a caller with the administrator role.
_MEDIA_LOOKUP="""SELECT q.writable, s.expires AS session_deadline,
    u.id,u.name,u.role,u.created,u.password,
    p.real_name AS x_profile_name,p.confirmed AS x_confirmed,
    s1.must_change AS x_must_change,s1.changed_at AS x_changed_at,a.enabled AS x_canvas_enabled,
    m.id AS file_id,m.user_id AS file_owner,m.path AS file_path,m.mime AS file_mime,
    m.size AS file_size,m.job_id AS file_job
  FROM (SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only')='off' AS writable) q
  LEFT JOIN public.sessions s ON q.writable AND s.token=%s AND s.expires>%s
  LEFT JOIN public.users u ON u.id=s.user_id
  LEFT JOIN public.user_profiles p ON p.user_id=u.id
  LEFT JOIN public.password_state s1 ON s1.user_id=u.id
  LEFT JOIN public.canvas_access a ON a.user_id=u.id
  LEFT JOIN public.media m ON m.id=%s AND m.user_id=u.id
"""

def media_session(token_digest,mid):
    """Only this immutable SELECT borrows an idle, unvalidated session.
    The fence is checked in the same SQL snapshot. Restore transaction mode
    before returning any connection to the normal pool. Drop on all errors.
    """
    from .database import connect_primary
    dsn=os.environ.get('COMFYLAN_DATABASE_URL')
    schema=os.environ.get('COMFYLAN_DB_SCHEMA','public')
    if not local_io.ENABLED or not dsn or schema!='public' or not local_io.NODE:
        raise psycopg.OperationalError('Missing local store or database')
    conn=_cached(dsn,schema)
    for attempt in range(2):
        recycled=conn is not None
        if not recycled:conn=_open(dsn,connect_primary)
        try:
            conn.autocommit=True
            row=conn.execute(_MEDIA_LOOKUP,(token_digest,time.time(),mid)).fetchone()
            conn.autocommit=False
            if not row or not row.pop('writable'):
                raise psycopg.OperationalError('Current writer required')
        except (psycopg.OperationalError,psycopg.InterfaceError,OSError):
            dead=conn.closed or conn.broken
            conn.close()
            if not (attempt==0 and recycled and dead):raise
            conn=None
            continue
        except BaseException:
            conn.close()
            raise
        give_back(dsn,conn,True)
        if not row['id'] or not row['session_deadline'] or row['session_deadline']<=time.time():return None
        return row
