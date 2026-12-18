"""Host-wide capacity leases. Lock files contain no task or account data."""
import errno
import os
from pathlib import Path

DATA=Path(os.environ.get("COMFYLAN_DATA",Path(__file__).resolve().parents[1]/"data"))
RUNTIME=Path(os.environ.get("FRAMEWEAVE_RUNTIME_DIR",DATA/"runtime"))
ROOT=RUNTIME/"capacity"

def lock_handle(handle):
    """Acquire an exclusive nonblocking lease until the handle is closed."""
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)

def acquire(channel,limit):
    if channel not in ('gpu','subscription','api','voice') or not 1<=limit<=5:
        raise ValueError('invalid capacity pool')
    ROOT.mkdir(parents=True,exist_ok=True)
    for index in range(limit):
        handle=(ROOT/f'{channel}-{index}.lock').open('a+b')
        try:
            handle.seek(0)
            lock_handle(handle)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES,errno.EAGAIN,errno.EDEADLK):continue
            raise
        return handle
    return None

def run_with_slot(slot,fn,*args):
    with slot:return fn(*args)

async def await_with_slot(slot,fn,*args):
    with slot:return await fn(*args)
