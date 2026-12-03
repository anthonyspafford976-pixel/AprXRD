"""Contain a refinement worker and all descendants for cancellation and service exit."""
import ctypes
import os
import signal
import subprocess
import sys
from pathlib import Path


class Worker:
    def __init__(self,config,root):
        self.job=None
        flags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0
        interpreter = Path(sys.executable)
        if interpreter.name.lower() == "pythonw.exe":
            interpreter = interpreter.with_name("python.exe")
        self.proc=subprocess.Popen([str(interpreter),"-I","-B","-u",str(Path(__file__).with_name("worker.py")),str(config)],
            cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
            creationflags=flags,start_new_session=os.name!="nt")
        try:
            if os.name=="nt":
                self.attach_windows_job()
            self.proc.stdin.write(b"run\n")
            self.proc.stdin.flush()
            self.proc.stdin.close()
        except BaseException:
            self.stop()
            self.proc.wait()
            raise

    def attach_windows_job(self):
        from ctypes import wintypes as w
        class Basic(ctypes.Structure):
            _fields_=[("per_process",ctypes.c_int64),("per_job",ctypes.c_int64),("flags",w.DWORD),
                      ("minimum",ctypes.c_size_t),("maximum",ctypes.c_size_t),("active",w.DWORD),
                      ("affinity",ctypes.c_size_t),("priority",w.DWORD),("scheduling",w.DWORD)]
        class Extended(ctypes.Structure):
            _fields_=[("basic",Basic),("io",ctypes.c_uint64*6),("memory",ctypes.c_size_t*4)]
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        for name,params,result in (
            ("CreateJobObjectW",[ctypes.c_void_p,w.LPCWSTR],w.HANDLE),
            ("SetInformationJobObject",[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD],w.BOOL),
            ("AssignProcessToJobObject",[w.HANDLE,w.HANDLE],w.BOOL),("CloseHandle",[w.HANDLE],w.BOOL)):
            fn=getattr(k,name)
            fn.argtypes=params
            fn.restype=result
        self.kernel=k
        self.job=k.CreateJobObjectW(None,None)
        info=Extended()
        info.basic.flags=0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.job or not k.SetInformationJobObject(self.job,9,ctypes.byref(info),ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not k.AssignProcessToJobObject(self.job,int(self.proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def stop(self):
        if self.job:
            self.kernel.CloseHandle(self.job)
            self.job=None
        if self.proc.poll() is None:
            if os.name=="nt":
                self.proc.kill()
            else:
                try:
                    os.killpg(self.proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def close(self):
        self.stop()
        self.proc.wait()
        self.proc.stdout.close()
