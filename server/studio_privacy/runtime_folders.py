"""Own only the private service's session directories. Retain failed removals for retry."""
from ..shared_capacity import lock_handle, RUNTIME
import re
import shutil
import stat
import time
import uuid
from pathlib import Path
from threading import RLock

DEFAULT_ROOT = RUNTIME / "private-sessions"

def reparse(path):
    return bool(getattr(path.lstat(),'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)

class RuntimeFolders:
    def __init__(self, root=DEFAULT_ROOT):
        root = Path(root).absolute()
        root.mkdir(parents=True, exist_ok=True)
        if reparse(root) or root.resolve() != root:
            raise ValueError('private runtime root must be a local directory')
        self.root = root
        self.lock = RLock()
        self.active = set()
        lockfile = root / '.service.lock'
        if lockfile.exists() and reparse(lockfile):
            raise ValueError('invalid service lock')
        self.handle = lockfile.open('a+b')
        try:
            self.handle.seek(0)
            lock_handle(self.handle)
        except BaseException:
            self.handle.close()
            raise
        self.reap()

    def allocate(self):
        with self.lock:
            path = self.root / ('session-'+uuid.uuid4().hex)
            path.mkdir()
            self.active.add(path)
            return path

    def reap(self):
        with self.lock:
            for path in self.root.glob('session-*'):
                if path in self.active or not re.fullmatch(r'session-[0-9a-f]{32}', path.name):
                    continue
                if reparse(path) or path.resolve().parent != self.root:
                    raise ValueError('unsafe private session directory')
                try:
                    shutil.rmtree(path)
                except PermissionError:
                    # A worker/Windows antivirus may still have the file open.
                    continue

    def discard(self,path):
        with self.lock:
            if path not in self.active:
                raise ValueError('unknown session directory')
            self.active.remove(path)
            for attempt in range(16):
                self.reap()
                if not path.exists():
                    return
                time.sleep(.1)
            raise PermissionError('private session removal pending')

    def close(self):
        with self.lock:
            self.active.clear()
            try:self.reap()
            finally:self.handle.close()
