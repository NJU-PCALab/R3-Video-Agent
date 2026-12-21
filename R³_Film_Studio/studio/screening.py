"""Read-only lookup of pre-verified, content-addressed screening copies."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading


def _stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _regular(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode):
        raise ValueError('not a regular file')
    return _stamp(st)


def _digest(path, expected):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        if _stamp(os.fstat(f.fileno())) != expected:
            return None
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
        if _stamp(os.fstat(f.fileno())) == expected and _regular(path) == expected:
            return h.hexdigest()
    return None


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def _positive_int(value):
    return type(value) is int and value > 0


class PreviewLibrary:
    def __init__(self, data):
        self.root = Path(data).resolve() / 'screening'
        self._lock = threading.RLock()
        self._stamp = None
        self._entries = {}
        self._verified = {}

    def _load(self):
        if not stat.S_ISDIR(self.root.lstat().st_mode):
            raise ValueError('unexpected screening root')
        path = self.root / 'manifest.json'
        stamp = _regular(path)
        if self._stamp == stamp:
            return
        self._stamp = None
        self._entries.clear()
        self._verified.clear()
        if stamp[2] > 256 * 1024:
            return
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
            doc = json.load(f)
            if _stamp(os.fstat(f.fileno())) != stamp or _regular(path) != stamp:
                return
        entries = {}
        if doc['schema'] != 1 or not isinstance(doc['entries'], list):
            return
        for item in doc['entries']:
            key = item['project'], item['token']
            if key in entries:
                raise ValueError('duplicate screening binding')
            entries[key] = item
        self._entries = entries
        self._stamp = stamp

    def _get(self, project, token, source_path):
        if not isinstance(project, str) or not isinstance(token, str) or not source_path:
            return None
        if not re.fullmatch('[0-9a-f]{44}', token):
            return None
        key = project, token
        try:
            with self._lock:
                self._load()
                if key not in self._entries:
                    return None
                item = self._entries[key]
                source, proxy = item['source'], item['preview']
                evidence = item['evidence']
                src = Path(source_path)
                if not src.is_absolute() or str(src) != source['path'] or src.resolve(strict=True) != src:
                    return None
                if not _sha(source['sha256']) or not _sha(proxy['sha256']):
                    return None
                folder = self.root / 'media'
                if not stat.S_ISDIR(folder.lstat().st_mode):
                    return None
                dst = folder / (proxy['sha256'] + '.mp4')
                a, b = _regular(src), _regular(dst)
                if a[2] != source['bytes'] or b[2] != proxy['bytes'] or not min(a[2], b[2]):
                    return None
                for field in ('frames', 'audio_packets'):
                    if not _positive_int(source[field]) or source[field] != proxy[field]:
                        return None
                if not _sha(source['audio_sha256']) or source['audio_sha256'] != proxy['audio_sha256']:
                    return None
                if evidence['audio_pts_delta'] != 0 or not 0 <= evidence['video_pts_delta'] <= 0.001:
                    return None
                if not all(_positive_int(proxy[f]) for f in ('width', 'height')):
                    return None
                if not all(math.isfinite(v['seconds']) and v['seconds'] > 0 for v in (source, proxy)):
                    return None
                if abs(source['seconds'] - proxy['seconds']) > 0.002:
                    return None
                stamps = a, b
                if self._verified.get(key) != stamps:
                    if _digest(src, a) != source['sha256'] or _digest(dst, b) != proxy['sha256']:
                        self._verified.pop(key, None)
                        return None
                    self._verified[key] = stamps
                return dst, {f: proxy[f] for f in ('width', 'height', 'bytes', 'seconds', 'frames')}
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError):
            return None

    def info(self, project, token, source_path):
        result = self._get(project, token, source_path)
        return result[1] if result else None

    def file(self, project, token, source_path):
        result = self._get(project, token, source_path)
        return result[0] if result else None
