"""Windows SSH process ownership: no tunnel survives a dead controller."""
import ctypes
import os
import subprocess
from ctypes import wintypes


def spawn_tunnel(command, **kwargs):
    if os.name!='nt':return subprocess.Popen(command,**kwargs)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    class Basic(ctypes.Structure):
        _fields_=[('process_time',ctypes.c_longlong),('job_time',ctypes.c_longlong),('flags',wintypes.DWORD),('min_ws',ctypes.c_size_t),('max_ws',ctypes.c_size_t),('active',wintypes.DWORD),('affinity',ctypes.c_size_t),('priority',wintypes.DWORD),('scheduling',wintypes.DWORD)]
    class Extended(ctypes.Structure):
        _fields_=[('basic',Basic),('io',ctypes.c_ulonglong*6),('process_memory',ctypes.c_size_t),('job_memory',ctypes.c_size_t),('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
    class ThreadEntry(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('usage',wintypes.DWORD),('tid',wintypes.DWORD),('pid',wintypes.DWORD),('base',wintypes.LONG),('delta',wintypes.LONG),('flags',wintypes.DWORD)]
    kernel.CreateJobObjectW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR];kernel.CreateJobObjectW.restype=wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes=[wintypes.HANDLE,wintypes.HANDLE]
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    kernel.CreateToolhelp32Snapshot.argtypes=[wintypes.DWORD,wintypes.DWORD];kernel.CreateToolhelp32Snapshot.restype=wintypes.HANDLE
    kernel.Thread32First.argtypes=[wintypes.HANDLE,ctypes.POINTER(ThreadEntry)];kernel.Thread32Next.argtypes=kernel.Thread32First.argtypes
    kernel.OpenThread.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenThread.restype=wintypes.HANDLE
    kernel.ResumeThread.argtypes=[wintypes.HANDLE];kernel.ResumeThread.restype=wintypes.DWORD
    job=kernel.CreateJobObjectW(None,None)
    if not job:raise ctypes.WinError(ctypes.get_last_error())
    process=None;snapshot=None
    try:
        limits=Extended();limits.basic.flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        # Suspend until ownership is established: no spawn/parent-death race.
        kwargs['creationflags']=kwargs.get('creationflags',0)|0x4
        process=subprocess.Popen(command,**kwargs)
        if not kernel.AssignProcessToJobObject(job,wintypes.HANDLE(int(process._handle))):
            raise ctypes.WinError(ctypes.get_last_error())
        snapshot=kernel.CreateToolhelp32Snapshot(0x4,0)
        if snapshot==wintypes.HANDLE(-1).value:raise ctypes.WinError(ctypes.get_last_error())
        entry=ThreadEntry();entry.size=ctypes.sizeof(entry);found=kernel.Thread32First(snapshot,ctypes.byref(entry));resumed=False
        while found:
            if entry.pid==process.pid:
                thread=kernel.OpenThread(0x0002,False,entry.tid)
                if not thread:raise ctypes.WinError(ctypes.get_last_error())
                try:
                    if kernel.ResumeThread(thread)==0xffffffff:raise ctypes.WinError(ctypes.get_last_error())
                    resumed=True
                finally:kernel.CloseHandle(thread)
                break
            found=kernel.Thread32Next(snapshot,ctypes.byref(entry))
        if not resumed:raise RuntimeError('SSH process primary thread not found')
        process._comfylan_job=job
        return process
    except BaseException:
        if process is not None:
            process.kill();process.wait(timeout=5)
        kernel.CloseHandle(job)
        raise
    finally:
        if snapshot and snapshot!=wintypes.HANDLE(-1).value:kernel.CloseHandle(snapshot)


def release_tunnel(process):
    handle=getattr(process,'_comfylan_job',None)
    if handle:
        process._comfylan_job=None
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.CloseHandle.argtypes=[wintypes.HANDLE]
        kernel.CloseHandle(handle)
