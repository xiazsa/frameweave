"""Use the original canvas revision and library handlers against session-only SQLite."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from fastapi import FastAPI
from fastapi.routing import APIRoute
from server.canvas import register

class SessionCanvas:
    def __init__(self, owner, folder):
        self.lock = RLock()
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA temp_store=MEMORY')
        self.conn.execute('PRAGMA max_page_count=8192')
        self.conn.executescript('CREATE TABLE users(id TEXT PRIMARY KEY,role TEXT);'
                                'CREATE TABLE media(id TEXT PRIMARY KEY,user_id TEXT,path TEXT,mime TEXT,size INTEGER,job_id TEXT);')
        self.conn.execute('INSERT INTO users VALUES(?,?)',(owner,'admin'))
        self.conn.commit()
        self.app = FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
        def account():
            return {'id':owner,'role':'admin'}
        register(self.app,self.connection,account,account,folder,storage_root=folder/'assets')
        from fastapi.responses import Response
        import re
        allowed = re.compile(r'/api/(?:canvas-library|storage|canvas-assets(?:/(?:images|media|[a-f0-9]{32}/reference))?|canvases(?:/[^/]+(?:/restore)?)?)')
        @self.app.middleware('http')
        async def restrict(request, call_next):
            if not allowed.fullmatch(request.url.path):
                return Response(status_code=404)
            response = await call_next(request)
            response.headers['Cache-Control']='private, no-store'
            return response

    @contextmanager
    def connection(self):
        with self.lock, self.conn:
            yield self.conn

    def close(self):
        with self.lock:
            self.conn.close()
