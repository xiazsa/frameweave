"""Single-writer, bounded cache for immutable FrameWeave outputs. Never serves as the authority for access."""
from pathlib import Path
from collections import OrderedDict
import os, time, re, threading, logging, shutil
from .shared_capacity import lock_handle

LIMIT = 100_000_000_000
ROOT = Path(os.environ["FRAMEWEAVE_CACHE_DIR"])/"frameweave-outputs" if os.environ.get("FRAMEWEAVE_CACHE_DIR") else None
log = logging.getLogger('uvicorn.error')

def allocated(n):
    return (n+4095)//4096*4096

class Cache:
    def __init__(self, root, limit):
        self.root, self.limit = root, limit
        self.mutex = threading.Lock()
        self.keys = [threading.Lock() for _ in range(128)]
        self.guard = (root/'.writer').open('a+b')
        lock_handle(self.guard)
        self.used = 4096
        files = []
        for f in root.iterdir():
            if re.fullmatch('[a-f0-9]{32}[.]partial', f.name):
                f.unlink()
            elif re.fullmatch('[a-f0-9]{32}[.]bin', f.name):
                st = f.stat()
                files.append((st.st_atime, f.stem, allocated(st.st_size)))
        self.index = OrderedDict()
        for at, key, n in sorted(files):
            self.index[key] = (n, at)
            self.used += n

    def reserve(self, n):
        if n+4096 > self.limit or shutil.disk_usage(self.root).free < n+2_000_000_000:
            return False
        while self.used+n > self.limit:
            if not self.index:
                return False
            old = next(iter(self.index))
            size, at = self.index[old]
            if time.time()-at < 120:
                return False
            (self.root/(old+'.bin')).unlink(missing_ok=True)
            del self.index[old]
            self.used -= size
        self.used += n
        return True

    def load(self, mid, source, size, upload=None):
        source = Path(source)
        if not re.fullmatch('[a-f0-9]{32}', mid) or source.stem != mid or size <= 0:
            return source
        target = self.root/(mid+'.bin')
        temp = self.root/(mid+'.partial')
        n = allocated(size)
        with self.keys[int(mid[:2],16)%128]:
            with self.mutex:
                if mid in self.index:
                    if target.is_file() and target.stat().st_size == size:
                        self.index.move_to_end(mid)
                        self.index[mid] = (n,time.time())
                        return target
                    target.unlink(missing_ok=True)
                    self.used -= self.index.pop(mid)[0]
                if not self.reserve(n):
                    return source
            committed = False
            try:
                with temp.open('xb') as out:
                    if upload is not None:
                        upload.seek(0)
                        self.copy(upload,out,size)
                    else:
                        with source.open('rb') as src:
                            self.copy(src,out,size)
                with self.mutex:
                    os.replace(temp,target)
                    self.index[mid] = (n,time.time())
                    committed = True
                return target
            finally:
                if not committed:
                    temp.unlink(missing_ok=True)
                    with self.mutex:
                        self.used -= n

    @staticmethod
    def copy(src,out,size):
        while size:
            block = src.read(min(size,1024*1024))
            if not block:
                raise OSError('short output')
            out.write(block)
            size -= len(block)
        if src.read(1):
            raise OSError('unexpected output length')

_instance = None
_init = threading.Lock()
def local_output(mid, path, size, upload=None):
    global _instance
    if ROOT is None or os.environ.get('COMFYLAN_PRIVATE_CHILD') == '1':
        return path
    try:
        with _init:
            if _instance is None:
                ROOT.mkdir(parents=True, exist_ok=True)
                _instance = Cache(ROOT, LIMIT)
        return _instance.load(mid,path,size,upload)
    except Exception:
        log.warning('Local output cache unavailable, using original',exc_info=True)
        return path
