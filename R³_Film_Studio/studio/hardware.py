"""Read-only, short-lived telemetry cache for the server workbench."""
import csv
import io
import shutil
import subprocess
import threading
import time


class Hardware:
    def __init__(self):
        self.lock=threading.Lock()
        self.cached=None
        self.until=0

    def snapshot(self):
        with self.lock:
            now=time.monotonic()
            if self.cached is not None and now<self.until:
                return self.cached
            devices=[]
            binary=shutil.which('nvidia-smi')
            if binary:
                try:
                    result=subprocess.run([binary,'--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu',
                        '--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=4,check=True)
                    def number(v):
                        return int(v.strip()) if v.strip().isdigit() else None
                    for idx,name,util,used,total,temp in csv.reader(io.StringIO(result.stdout),skipinitialspace=True):
                        devices.append(dict(index=number(idx),name=name.strip(),load=number(util),memory_used=number(used),
                                            memory_total=number(total),temperature=number(temp)))
                except (OSError,subprocess.SubprocessError,ValueError):
                    pass
            self.cached={'devices':devices,'measured_at':time.time(),'available':bool(devices)}
            self.until=time.monotonic()+8
            return self.cached
