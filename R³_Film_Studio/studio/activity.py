"""Small shared progress stream, scoped to projects currently open in the studio."""
import json
import threading


class Activity:
    def __init__(self,catalog,interval=4):
        self.catalog=catalog
        self.interval=interval
        self.slots=threading.BoundedSemaphore(16)
        self.changed=threading.Condition()
        self.watchers={}
        self.snapshots={}
        self.thread=None

    def open(self,project):
        if not self.slots.acquire(blocking=False):
            return False
        with self.changed:
            self.watchers[project]=self.watchers.get(project,0)+1
            if self.thread is None or not self.thread.is_alive():
                self.thread=threading.Thread(target=self._refresh,name='studio-progress',daemon=True)
                self.thread.start()
            self.changed.notify_all()
        return True

    def close(self,project):
        with self.changed:
            self.watchers[project]-=1
            if not self.watchers[project]:
                del self.watchers[project]
                self.snapshots.pop(project,None)
            self.changed.notify_all()
        self.slots.release()

    def _refresh(self):
        while True:
            with self.changed:
                if not self.watchers:
                    self.thread=None
                    return
                projects=list(self.watchers)
            for project in projects:
                try:
                    row=self.catalog.get(project)
                    stamp={key:row.get(key) for key in ('updated','status','stage','selected','total','final')} if row else {'status':'unavailable'}
                    packet=json.dumps(stamp,separators=(',',':'),allow_nan=False)
                except (OSError,ValueError,TypeError):
                    packet='{"status":"temporarily_unavailable"}'
                with self.changed:
                    if project in self.watchers and self.snapshots.get(project)!=packet:
                        self.snapshots[project]=packet
                        self.changed.notify_all()
            with self.changed:
                self.changed.wait_for(lambda:set(self.watchers)!=set(projects),self.interval)

    def next(self,project,previous,timeout=12):
        with self.changed:
            self.changed.wait_for(lambda:self.snapshots.get(project)!=previous,timeout)
            return self.snapshots.get(project)
