"""Session-scoped temporary content. No filesystem, database, or logging calls."""
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import RLock
from time import monotonic

@dataclass
class Session:
    owner: str
    expires: float
    items: dict = field(default_factory=dict)
    size: int = 0
    canvas: object = None
    folder: object = None
    backend: object = None

class PrivateStore:
    def __init__(self, ttl=600, limit=512*1024*1024, clock=monotonic, folders=None):
        self.ttl, self.limit, self.clock = ttl, limit, clock
        self.folders = folders
        self.sessions = {}
        self.lock = RLock()

    def sweep(self):
        with self.lock:
            now = self.clock()
            for key in tuple(self.sessions):
                if self.sessions[key].expires <= now:
                    session=self.sessions[key]
                    if session.backend is not None and session.backend.has_active_jobs():
                        session.expires=now+self.ttl
                    else:self._discard(key)

    def _discard(self, key):
        session = self.sessions.pop(key)
        if session.backend is not None:
            session.backend.close()
        if session.canvas is not None:
            session.canvas.close()
        if session.folder is not None:
            self.folders.discard(session.folder)

    def remaining(self, owner, key):
        with self.lock:
            session=self._session(owner,key)
            return max(0, session.expires-self.clock())

    def extend(self, owner, key, seconds):
        if seconds not in (600,1800,3600,7200):
            raise ValueError('invalid extension')
        with self.lock:
            session=self._session(owner,key)
            session.expires=min(session.expires+seconds,self.clock()+86400)
            return max(0,session.expires-self.clock())

    def backend_for(self,owner,key):
        from .original_backend import OriginalBackend
        with self.lock:
            session=self._session(owner,key)
            if session.backend is None:
                if self.folders is None:
                    raise RuntimeError('temporary storage unavailable')
                if session.folder is None:
                    session.folder=self.folders.allocate()
                session.backend=OriginalBackend(session.folder,owner)
            return session.backend

    def canvas_for(self, owner, key):
        from .session_canvas import SessionCanvas
        with self.lock:
            session = self._session(owner,key)
            if session.canvas is None:
                if self.folders is None:
                    raise RuntimeError("temporary storage unavailable")
                if session.folder is None:
                    session.folder = self.folders.allocate()
                session.canvas = SessionCanvas(owner,session.folder)
            return session.canvas

    def open(self, owner):
        with self.lock:
            self.sweep()
            if len(self.sessions) >= 128:
                raise BufferError('session limit')
            key = token_urlsafe(32)
            self.sessions[key] = Session(owner, self.clock()+self.ttl)
            return key

    def _session(self, owner, key):
        self.sweep()
        session = self.sessions.get(key)
        if not session or session.owner != owner:
            raise KeyError('session unavailable')
        return session

    def put(self, owner, key, content, mime):
        with self.lock:
            session = self._session(owner,key)
            if sum(s.size for s in self.sessions.values()) + len(content) > self.limit:
                raise BufferError('private storage full')
            item = token_urlsafe(24)
            session.items[item] = (bytes(content),mime)
            session.size += len(content)
            return item

    def read(self, owner, key, item):
        with self.lock:
            return self._session(owner,key).items[item]

    def close(self, owner, key):
        with self.lock:
            self._session(owner,key)
            self._discard(key)
