"""Windows kill-on-close process group for private workspace executors."""
import ctypes as C
from ctypes import wintypes as W
import json
import subprocess
import sys

kernel=C.WinDLL('kernel32',use_last_error=True)
def api(name,returns,*parameters):
    f=getattr(kernel,name)
    f.restype=returns
    f.argtypes=parameters
    return f
create=api('CreateJobObjectW',W.HANDLE,W.LPVOID,W.LPCWSTR)
configure=api('SetInformationJobObject',W.BOOL,W.HANDLE,C.c_int,W.LPVOID,W.DWORD)
assign=api('AssignProcessToJobObject',W.BOOL,W.HANDLE,W.HANDLE)
close=api('CloseHandle',W.BOOL,W.HANDLE)
class Basic(C.Structure):
    _fields_=[('user',C.c_int64),('total',C.c_int64),('flags',W.DWORD),
              ('min',C.c_size_t),('max',C.c_size_t),('active',W.DWORD),
              ('affinity',C.c_size_t),('priority',W.DWORD),('scheduling',W.DWORD)]
class Extended(C.Structure):
    _fields_=[('basic',Basic),('io',C.c_uint64*6),('memory',C.c_size_t*4)]

class ProcessGroup:
    def __init__(self):
        self.handle=create(None,None)
        if not self.handle:raise C.WinError(C.get_last_error())
        limits=Extended()
        limits.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not configure(self.handle,9,C.byref(limits),C.sizeof(limits)):
            error=C.WinError(C.get_last_error())
            self.close()
            raise error

    def start(self,args,*,cwd,env):
        # The base interpreter waits for assignment before launching a venv
        # redirector or model process. None of its descendants can outlive us.
        bootstrap="import json,subprocess,sys; a=json.loads(sys.stdin.buffer.readline());sys.exit(subprocess.call(a,stdin=subprocess.DEVNULL))"
        p=subprocess.Popen([sys._base_executable,'-I','-S','-c',bootstrap],cwd=cwd,env=env,
                           stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            if not assign(self.handle,int(p._handle)):raise C.WinError(C.get_last_error())
            p.stdin.write(json.dumps(list(map(str,args))).encode()+b'\n')
            p.stdin.close()
            return p
        except BaseException:
            p.kill()
            p.wait()
            raise

    def close(self):
        if self.handle:
            close(self.handle)
            self.handle=None
