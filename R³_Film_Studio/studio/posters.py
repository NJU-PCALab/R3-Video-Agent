"""Small on-demand film stills and durations in the Studio's own cache."""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def _signature(path):
    stat = path.stat()
    source = f'{path}\0{stat.st_dev}\0{stat.st_ino}\0{stat.st_size}\0{stat.st_mtime_ns}'
    return hashlib.sha256(source.encode()).hexdigest()


def _command(media_bin, binary):
    found = Path(media_bin) / binary if media_bin else shutil.which(binary)
    if found and os.access(found,os.X_OK):
        return str(found)
    return None


class Posters:
    """One low-priority decoder. Requested cards take precedence over prewarming."""
    def __init__(self,cache_dir,media_bin=None):
        self.cache = Path(cache_dir)
        self.cache.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.ffmpeg = _command(media_bin,'ffmpeg')
        self.ffprobe = _command(media_bin,'ffprobe')
        self._queue = queue.PriorityQueue(maxsize=48)
        self._lock = threading.Lock()
        self._seq = itertools.count()
        self._pending = {}
        self._failed = {}
        self._thread = None
        self._probe_slots = threading.BoundedSemaphore(2)

    def _worker(self):
        while True:
            try:
                _, _, src, out, width, done = self._queue.get(timeout=20)
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        self._thread=None
                        return
                continue
            try:
                if not out.is_file():
                    self._encode(src,out,width)
            except (OSError,RuntimeError,subprocess.SubprocessError):
                with self._lock:
                    self._failed[out]=time.monotonic()+60
            finally:
                with self._lock:
                    self._pending.pop(out,None)
                    done.set()
                self._queue.task_done()

    def _encode(self,src,out,width):
        with tempfile.TemporaryDirectory(dir=self.cache) as temp:
            image=Path(temp)/'poster.jpg'
            family = src.suffix.lower()
            is_video = family in ('.mp4','.mov','.webm')
            if not is_video and family not in ('.png','.jpg','.jpeg','.webp'):
                raise ValueError('Unsupported poster input')
            filter_ = f'scale=w=min(iw\\,{width}):h=min(ih\\,{width}):force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1'
            base_cmd = [self.ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y','-protocol_whitelist','file','-threads','1']
            if is_video:
                fmt = 'matroska,webm' if family=='.webm' else 'mov'
                base_cmd += ['-format_whitelist',fmt]
            for seek in ([1.5,0] if is_video else [0]):
                cmd=base_cmd+(['-ss',str(seek)] if seek else [])+['-i',str(src),'-map','0:v:0','-frames:v','1','-an','-sn','-dn','-filter_threads','1',
                    '-vf',filter_,'-threads','1','-q:v','4','-f','image2',str(image)]
                completed=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=12,check=False)
                if completed.returncode==0 and image.is_file() and image.stat().st_size>0:
                    os.replace(image,out)
                    return
            raise RuntimeError('Poster unavailable')

    def _enqueue(self,project_id,catalog,width,priority,media_token=None):
        row=catalog.get(project_id)
        if not row or width not in (384,640,1280):
            return None,None
        src=None
        for token in ((media_token,) if media_token else (row.get('cover'),row.get('poster_source'))):
            if token:
                src=catalog.resolve_for(project_id,token)
                if src:break
        if not src:return None,None
        # The showcase already supplies curated, small JPEGs.
        if row.get('cover') and src.suffix.lower() in ('.jpg','.jpeg') and src.stat().st_size<400_000:
            return src,None
        if src.suffix.lower() not in ('.mp4','.mov','.webm','.png','.webp','.jpg','.jpeg'):
            return None,None
        if not self.ffmpeg:return None,None
        try:
            out=self.cache/f'{_signature(src)}_{width}.jpg'
        except OSError:
            return None,None
        if out.is_file():return out,None
        with self._lock:
            if self._failed.get(out,0)>time.monotonic():return None,None
            if out in self._pending:return out,self._pending[out]
            done=threading.Event()
            if priority and self._queue.qsize()>=12:return None,None
            try:self._queue.put_nowait((priority,next(self._seq),src,out,width,done))
            except queue.Full:return None,None
            self._pending[out]=done
            if self._thread is None or not self._thread.is_alive():
                self._thread=threading.Thread(target=self._worker,name='film-still',daemon=True)
                self._thread.start()
        return out,done

    def thumbnail(self,project_id,catalog,width=640,media_token=None):
        try:
            path,event=self._enqueue(project_id,catalog,width,0,media_token)
            if event:event.wait(14)
            return path if path and path.is_file() else None
        except OSError:
            return None

    def prewarm(self,rows,catalog):
        for row in list(rows)[:12]:
            if row.get('id'):
                try:self._enqueue(row['id'],catalog,640,1)
                except OSError:continue

    def duration(self,project_id,catalog,media_token=None):
        row=catalog.get(project_id)
        if not row:return None
        if not media_token and row.get('seconds'):return row['seconds']
        token = media_token or row.get('final')
        if not token or not self.ffprobe:return None
        src=catalog.resolve_for(project_id,token)
        if not src:return None
        try:
            cache=self.cache/f'{_signature(src)}.seconds'
            if cache.is_file():return float(cache.read_text())
            if not self._probe_slots.acquire(timeout=.5):return None
            try:
                cmd=[self.ffprobe,'-v','error','-protocol_whitelist','file','-show_entries','format=duration','-of','json',str(src)]
                output=subprocess.run(cmd,capture_output=True,timeout=6,check=True)
                seconds=float(json.loads(output.stdout)['format']['duration'])
                if not math.isfinite(seconds) or seconds<=0:return None
                with tempfile.NamedTemporaryFile('w',dir=self.cache,delete=False) as stream:
                    stream.write(str(seconds))
                os.replace(stream.name,cache)
                return seconds
            finally:
                self._probe_slots.release()
        except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
            return None
