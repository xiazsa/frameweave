"""Single cloud controller, backed by a session lock on the fenced PG primary.

Requires the PostgreSQL cluster's tested Patroni/watchdog fencing. The database
lock is not a substitute for fencing. Ambiguous provider writes still require
their durable intent/reconciliation records and are never retried here.
"""
import hashlib
import logging
import os
import socket
import threading


class CloudControllerUnavailable(Exception):
    pass


class CloudLease:
    def __init__(self):
        self.connection = None
        self.owned = False
        self.wait_for_preferred = False
        self.failure = 'uninitialized'
        self.lock = threading.RLock()
        schema = os.environ.get('COMFYLAN_DB_SCHEMA','public')
        self.key = int.from_bytes(hashlib.sha256(('cloud-controller:'+schema).encode()).digest()[:8], 'big', signed=True)

    def close(self):
        with self.lock:
            self.owned = False
            if self.connection:
                self.connection.close()
                self.connection = None

    def poll(self):
        import psycopg
        with self.lock:
            try:
                if self.wait_for_preferred:
                    self.failure = 'other_controller'
                    return False
                if not self.connection:
                    self.connection = psycopg.connect(os.environ['COMFYLAN_DATABASE_URL'], autocommit=True,
                        application_name='frameweave-controller/'+socket.gethostname().upper(),connect_timeout=3,target_session_attrs='read-write',
                        keepalives=1,keepalives_idle=5,keepalives_interval=3,keepalives_count=3,
                        options='-c statement_timeout=3000')
                    self.owned = self.connection.execute('SELECT pg_try_advisory_lock(%s)',(self.key,)).fetchone()[0]
                    if not self.owned:
                        self.close();self.failure = 'other_controller';return False
                if self.connection.execute('SELECT pg_is_in_recovery()').fetchone()[0]:
                    self.close();self.failure = 'database_recovery';return False
                self.failure = ''
                return self.owned
            except (psycopg.Error, KeyError, OSError) as exc:
                if self.failure != 'database_connection':
                    logging.warning('Cloud lease unavailable (%s, SQLSTATE=%s)', type(exc).__name__, getattr(exc, 'sqlstate', None))
                self.close();self.failure = 'database_connection';return False

    def require(self):
        with self.lock:
            # Reacquire after recovery without waiting for the background tick.
            # Retry only a broken lease connection, never a provider operation.
            had_connection = self.connection is not None
            if self.poll():
                return
            if had_connection and self.failure == 'database_connection' and self.poll():
                return
            if self.failure == 'other_controller':
                message = '云控制由其他节点持有，请通过当前控制节点重试'
            else:
                message = '云控制暂时无法连接可写主数据库，正在恢复连接，请稍后重试'
            raise CloudControllerUnavailable(message)


class ControllerLock:
    def __init__(self, lease):
        self.local=threading.RLock()
        self.lease=lease

    def __enter__(self):
        self.local.acquire()
        try:
            self.lease.require()
        except BaseException:
            self.local.release();raise
        return self

    def __exit__(self,*args):
        self.local.release()
