"""Non-destructive, CPU-only editing of server-resident catalog media.

Output timebase is 24 fps with 2,000 stereo PCM samples per video frame.
The caller supplies a project-scoped media resolver and authenticated HTTP routes.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
import fcntl
import hashlib
import array
import wave
import sys
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

FPS = 24
RATE = 48000
SAMPLES = RATE // FPS
MAX_SECONDS = 3600
MAX_LONG_EDGE = 3840
MAX_SHORT_EDGE = 2160
PRIVATE_FORMATS = "mov,wav,matroska"
ACTIVE = {"queued", "running"}


class EditError(ValueError):
    """Safe to display to a studio user."""


class EditConflict(EditError):
    """Current edit has changed or the requested action conflicts."""


class Cancelled(EditError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def valid_text(value, name, limit, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise EditError(f"无效的{name}")
    return value.strip()


def sec_to_frame(val):
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not 0 <= val <= MAX_SECONDS or not math.isfinite(val):
        raise EditError("剪点必须是有效范围内的秒数")
    return math.floor(val * FPS + 0.5)


def normalize(clips):
    if not isinstance(clips, list) or not 1 <= len(clips) <= 400:
        raise EditError("请选择 1 至 400 个片段")
    result = []
    for item in clips:
        if not isinstance(item, dict):
            raise EditError("无效的时间线片段")
        media = valid_text(item.get("media_id"), "视频素材", 256)
        audio = valid_text(item["audio_id"], "音轨", 256) if item.get("audio_id") else None
        clip_id = valid_text(item.get("clip_id") or media, "片段编号", 256)
        start = sec_to_frame(item.get("in_s", 0))
        end = sec_to_frame(item["out_s"]) if item.get("out_s") is not None else None
        if end is not None and end <= start:
            raise EditError("出点须晚于入点至少一帧")
        result.append({"clip_id": clip_id, "media_id": media, "audio_id": audio,
                       "in_s": start / FPS, "out_s": end / FPS if end is not None else None})
    return result



def sha256(path, update):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            digest.update(block)
    update()
    return digest.hexdigest()


def dialogue_cut(video, audio, frames, clip, update):
    """Only trim verified silent edges around observed words on source-bound native PCM."""
    unchanged = (0, frames, clip)
    if video.name != "viewing.mp4" or not audio or audio.name != "native_audio.wav" or audio.parent != video.parent:
        return unchanged
    try:
        # Resolve no paths from receipts or HTTP. These exact siblings are optional evidence only.
        paths = [video.parent / name for name in ("receipt.json", "request.json")]
        if any(p.is_symlink() or p.stat().st_size > 4_000_000 for p in paths):
            return unchanged
        receipt, request = [json.loads(p.read_text()) for p in paths]
        obs = receipt.get("native_blind_speech", {})
        words, vad = obs.get("words"), obs.get("vad")
        if (not isinstance(words, list) or not words or not isinstance(vad, list) or not vad
                or obs.get("target_dialogue_supplied") is not False
                or not obs.get("text") or not obs.get("source_audio_sha256")
                or obs["source_audio_sha256"] != receipt.get("source_sha256")
                or receipt.get("frames") != frames or receipt.get("fps") != FPS):
            return unchanged
        intervals = [w["timestamp"] for w in words] + [(v["start"], v["end"]) for v in vad]
        bounds = []
        for a, z in intervals:
            if not (math.isfinite(a) and math.isfinite(z) and 0 <= a <= z <= frames / FPS + .05):
                return unchanged
            bounds.append((a, z))
        # Retain half a second before any detected voice and three quarters after.
        # Limit each shift to half a second and retain at least two seconds overall.
        start = max(0, min(12, math.floor(min(a for a,z in bounds) * FPS) - 12))
        tail = max(0, min(12, frames - math.ceil(max(z for a,z in bounds) * FPS) - 18))
        if request.get("task") == "fl2va" or receipt.get("protected_first_endpoint"):
            start = 0
        if receipt.get("protected_endpoint") or (request.get("task") == "fl2va"
                and any(c.get("frame_index") == -1 for c in request.get("conditions", []))):
            tail = 0
        if not start and not tail or frames - start - tail < 2*FPS:
            return unchanged
        if not (receipt.get("sha256") == sha256(video, update) and receipt.get("audio_sha256") == sha256(audio, update)):
            return unchanged
        with wave.open(str(audio), "rb") as w:
            if w.getsampwidth() != 2 or w.getcomptype() != "NONE":
                return unchanged
            def quiet(first, last):
                rate = w.getframerate()
                i, j = round(first * rate / FPS), round(last * rate / FPS)
                if j > w.getnframes() or j <= i:
                    return False
                w.setpos(i)
                data = array.array("h", w.readframes(j-i))
                if sys.byteorder != "little":
                    data.byteswap()
                # Peak must be below -42 dBFS across all channels and all discarded samples.
                return len(data) == (j-i)*w.getnchannels() and max(abs(x) for x in data) <= 260
            if start and not quiet(0, start):
                start = 0
            if tail and not quiet(frames-tail, frames):
                tail = 0
        if not start and not tail:
            return unchanged
        return start, frames-tail, {**clip, "auto_trim": {"head_frames":start, "tail_frames":tail,
                                    "basis":"verified_words_vad_quiet_pcm"}}
    except Cancelled:
        raise
    except (KeyError, TypeError, ValueError, OSError, wave.Error, EOFError):
        return unchanged

def atomic_json(path, data):
    data_bytes = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".state.", delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(data_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def state_for(folder, project):
    path = folder / "state.json"
    if path.exists():
        return json.loads(path.read_text())
    return {"project": project, "current": None, "versions": [], "jobs": []}


def public_job(job):
    keys = ("id", "status", "phase", "done", "total", "title", "created_at", "updated_at",
            "version", "base", "error", "applied", "style")
    return {k: job[k] for k in keys if k in job}


class Editor:
    def __init__(self, root, resolve_media, ffmpeg="ffmpeg", ffprobe="ffprobe"):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.resolve_media = resolve_media
        self.ffmpeg = str(ffmpeg)
        self.ffprobe = str(ffprobe)
        self.gallery_cache = {}
        self.gallery_lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._work, daemon=True, name="studio-edit")
        self.thread.start()

    def _folder(self, project):
        project = valid_text(project, "项目", 256)
        return self.root / hashlib.sha256(project.encode()).hexdigest()

    @contextmanager
    def _lock(self, folder):
        folder.mkdir(mode=0o700, exist_ok=True)
        with (folder / "edit.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def status(self, project):
        folder = self._folder(project)
        state = state_for(folder, project)
        current = state["current"]
        picked = next((v for v in state["versions"] if v["id"] == current), {})
        all_versions = [dict(revision=i, **{k:v for k,v in version.items() if k not in ("clips","revision")})
                        for i,version in enumerate(state["versions"], 1)]
        all_versions.reverse()
        return {"current": current, "timeline": picked.get("clips", []), "draft": state.get("draft"),
                "versions": [v for v in all_versions if not v.get("archived_at")],
                "archived": [v for v in all_versions if v.get("archived_at")],
                "jobs": [public_job(j) for j in reversed(state["jobs"][-100:])]}

    def published(self, catalog):
        """List completed edit exports; source catalog titles and access are resolved live."""
        with self.gallery_lock:
            refreshed = {}
            for folder in self.root.iterdir():
                if not re.fullmatch(r"[0-9a-f]{64}", folder.name) or folder.is_symlink():
                    continue
                manifest = folder / "state.json"
                try:
                    if manifest.is_symlink():
                        continue
                    meta = manifest.stat()
                    # Publication, archive, and checkout atomically replace the manifest.
                    # Removing a previously published movie also changes its directory.
                    stamp = (meta.st_ino, meta.st_mtime_ns, meta.st_size, folder.stat().st_mtime_ns)
                    cached = self.gallery_cache.get(folder)
                    if cached is None or cached[0] != stamp:
                        state = state_for(folder, "")
                        project = state["project"]
                        if self._folder(project) != folder:
                            continue
                        rows = []
                        for revision, item in enumerate(state["versions"],1):
                            if not isinstance(item, dict) or item.get("archived_at"):
                                continue
                            vid = item.get("id")
                            if not isinstance(vid,str) or not re.fullmatch(r"v-[0-9a-f]{32}",vid):
                                continue
                            movie = folder / (vid + ".mp4")
                            if movie.is_symlink() or not movie.is_file() or not movie.stat().st_size:
                                continue
                            frames = item.get("frames")
                            if type(frames) is not int or frames <= 0:
                                continue
                            rows.append({"id":vid, "project":project, "version_title":str(item.get("title") or "剪辑成片"),
                                         "seconds":frames/FPS, "frames":frames, "created_at":str(item.get("created_at") or ""),
                                         "revision":revision,"current":vid==state["current"]})
                        cached = (stamp, project, rows)
                    refreshed[folder] = cached
                except (OSError, KeyError, TypeError, ValueError):
                    continue
            self.gallery_cache = refreshed
        results = []
        for _, project, rows in refreshed.values():
            if rows:
                linked = catalog.get(project)
                if linked:
                    results.extend(dict(row,title=linked.get("title") or project) for row in rows)
        return sorted(results, key=lambda v:(v["created_at"],v["revision"],v["id"]), reverse=True)

    def draft(self, project, revision):
        folder = self._folder(project)
        head = state_for(folder, project).get("draft") or {}
        if type(revision) is not int or not 1 <= revision <= head.get("revision", 0):
            raise KeyError("找不到该草稿版本")
        return json.loads((folder / "drafts" / f"{revision}.json").read_text())

    def save_draft(self, project, changes):
        folder = self._folder(project)
        expected = changes.get("revision")
        if type(expected) is not int or expected < 0:
            raise EditError("请提供有效的草稿版本号")
        clips = [] if changes.get("clips") == [] else normalize(changes.get("clips"))
        cursor = changes.get("cursor", 0)
        if type(cursor) is not int or not 0 <= cursor < max(1,len(clips)):
            raise EditError("草稿播放头不在时间线内")
        style = changes.get("style", "original")
        if style not in ("original", "dialogue"):
            raise EditError("无效的剪辑方式")
        payload = {"clips": clips, "cursor": cursor, "base": changes.get("base"), "style": style,
                   "title": valid_text(changes.get("title") or "粗剪", "版本名", 100)}
        with self._lock(folder):
            state = state_for(folder, project)
            if payload["base"] != state["current"]:
                raise EditConflict("导出版本已更新，请先选择本草稿要使用的基线")
            head = state.get("draft") or {}
            revision = head.get("revision", 0)
            directory = folder / "drafts"
            if revision and expected in (revision,revision-1):
                previous = json.loads((directory / f"{revision}.json").read_text())
                if all(previous.get(k) == v for k,v in payload.items()):
                    return previous
            if expected != revision:
                raise EditConflict("另一窗口保存了新的草稿，请选择载入或保留本地修改")
            for token in {t for c in clips for t in (c["media_id"],c["audio_id"]) if t}:
                self._resolve(project, token)
            directory.mkdir(mode=0o700, exist_ok=True)
            meta = {"revision": revision+1, "updated_at": now(), "count": len(clips), "base": payload["base"]}
            record = {**payload, **meta}
            atomic_json(directory / f"{revision+1}.json", record)
            state["draft"] = meta
            atomic_json(folder / "state.json", state)
            return record

    def submit(self, project, clips, base=None, request_id=None, title="", style="original"):
        folder = self._folder(project)
        clips = normalize(clips)
        if style not in ("original", "dialogue"):
            raise EditError("无效的剪辑模式")
        title = valid_text(title or "自动剪辑", "版本名", 100)
        request = valid_text(request_id if request_id is not None else str(uuid.uuid4()), "请求编号", 128)
        with self._lock(folder):
            state = state_for(folder, project)
            existing = next((j for j in state["jobs"] if j["request"] == request), None)
            if existing:
                if (existing["base"], existing["clips"], existing["title"], existing.get("style","original")) != (base, clips, title, style):
                    raise EditConflict("请求编号已用于其他剪辑")
                return public_job(existing)
            if state["current"] != base:
                raise EditConflict("时间线已更新，请刷新后继续")
            if any(j["status"] in ACTIVE for j in state["jobs"]):
                raise EditConflict("这个项目已有剪辑正在导出")
            for token in {token for clip in clips for token in (clip["media_id"], clip["audio_id"]) if token}:
                self._resolve(project, token)
            stamp = now()
            job = {"id": uuid.uuid4().hex, "status": "queued", "created_at": stamp, "updated_at": stamp,
                   "phase": "queued", "done": 0, "total": len(clips), "clips": clips,
                   "base": base, "request": request, "title": title, "style": style}
            state["jobs"].append(job)
            (folder / "pending").touch(mode=0o600)
            atomic_json(folder / "state.json", state)
        self.wake.set()
        return public_job(job)

    def checkout(self, project, version, base):
        folder = self._folder(project)
        with self._lock(folder):
            state = state_for(folder, project)
            target = next((v for v in state["versions"] if v["id"] == version), None)
            if target is None:
                raise EditError("找不到该剪辑版本")
            if target.get("archived_at"):
                raise EditConflict("请先恢复该归档版本")
            if base != state["current"] and version != state["current"]:
                raise EditConflict("当前版本已改变，请刷新后切换")
            state["current"] = version
            atomic_json(folder / "state.json", state)
        return self.status(project)

    def archive(self, project, version, archived):
        if type(archived) is not bool:
            raise EditError("归档选项必须为布尔值")
        folder = self._folder(project)
        with self._lock(folder):
            state = state_for(folder, project)
            target = next((v for v in state["versions"] if v["id"] == version), None)
            if target is None:
                raise EditError("找不到该剪辑版本")
            if archived and state["current"] == version:
                raise EditConflict("请先切换到另一个版本，再归档当前版本")
            if archived and not target.get("archived_at"):
                target["archived_at"] = now()
                atomic_json(folder / "state.json", state)
            elif not archived and target.pop("archived_at", None):
                atomic_json(folder / "state.json", state)
        return self.status(project)

    def media(self, project, version):
        folder = self._folder(project)
        if not isinstance(version, str) or not re.fullmatch(r"v-[a-f0-9]{32}", version):
            return None
        if any(v["id"] == version for v in state_for(folder, project)["versions"]):
            path = folder / (version + ".mp4")
            return path if path.is_file() else None
        return None

    def cancel(self, project, job_id):
        folder = self._folder(project)
        with self._lock(folder):
            state = state_for(folder, project)
            job = next((j for j in state["jobs"] if j["id"] == job_id), None)
            if not job:
                raise EditError("找不到剪辑任务")
            if job["status"] in ACTIVE:
                job.update(status="cancelled", phase="cancelled", updated_at=now())
                atomic_json(folder / "state.json", state)
            return public_job(job)

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=6)

    def _resolve(self, project, token):
        path = self.resolve_media(project, token)
        if not path or not Path(path).is_file():
            raise EditError("素材尚未就绪，或不属于这个项目")
        return Path(path).resolve(strict=True)

    @staticmethod
    def _recover_staging(folder, state):
        published = {v["id"] for v in state["versions"]}
        for job in state["jobs"]:
            job_id = job.get("id", "")
            if job.get("status") in ACTIVE or not re.fullmatch(r"[a-f0-9]{32}", job_id):
                continue
            work = folder / ("work-" + job_id)
            if work.is_dir() and not work.is_symlink():
                shutil.rmtree(work)
            version = "v-" + job_id
            if version not in published:
                (folder/(version+".mp4")).unlink(missing_ok=True)

    def _next_job(self, folder, recovering):
        with self._lock(folder):
            state = state_for(folder, "")
            if recovering:
                self._recover_staging(folder, state)
            job = next((j for j in state["jobs"] if j["status"] in ACTIVE), None)
            if not job:
                (folder / "pending").unlink(missing_ok=True)
                return None
            (folder / "pending").touch(mode=0o600)
            job.update(status="running", phase="probing", done=0, updated_at=now())
            atomic_json(folder / "state.json", state)
            return state["project"], job

    def _work(self):
        discover = True
        unreadable = {}
        while not self.stop.is_set():
            self.wake.clear()
            try:
                with (self.root / "renderer.lock").open("a+b") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    recovering = discover
                    entries = self.root.glob("*/state.json" if discover else "*/pending")
                    discover = False
                    for entry in sorted(entries):
                        if self.stop.is_set():
                            return
                        folder = entry.parent
                        path = folder / "state.json"
                        try:
                            stamp = path.stat().st_mtime_ns if path.exists() else 0
                            if unreadable.get(path) == stamp:
                                continue
                            next_job = self._next_job(folder, recovering)
                            if next_job:
                                self._render_job(folder, *next_job)
                                self.wake.set()
                        except (ValueError, KeyError, TypeError):
                            unreadable[path] = stamp
                            logging.getLogger(__name__).exception("Invalid edit history, other projects continue")
                        except OSError:
                            logging.getLogger(__name__).exception("Edit storage unavailable")
            except BlockingIOError:
                pass
            except OSError:
                logging.getLogger(__name__).exception("Edit queue scan failed")
            self.wake.wait(2)

    def _render_job(self, folder, project, job):
        version = "v-" + job["id"]
        scratch = folder / ("work-" + job["id"])
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir(mode=0o700)
        def update(phase=None, done=None):
            if self.stop.is_set():
                raise Cancelled("服务即将重启")
            with self._lock(folder):
                state = state_for(folder, project)
                j = next(j for j in state["jobs"] if j["id"] == job["id"])
                if j["status"] == "cancelled":
                    raise Cancelled("已取消")
                if phase is not None:
                    j.update(phase=phase, updated_at=now())
                    if done is not None:
                        j["done"] = done
                    atomic_json(folder / "state.json", state)
        try:
            info = self._render(scratch, project, job["clips"], update, job.get("style","original"))
            with self._lock(folder):
                state = state_for(folder, project)
                j = next(j for j in state["jobs"] if j["id"] == job["id"])
                if j["status"] == "cancelled":
                    return
                os.replace(scratch / "export.mp4", folder / (version + ".mp4"))
                state["versions"].append(dict(id=version, parent=job["base"], title=job["title"], created_at=now(), **info))
                apply = state["current"] == job["base"]
                if apply:
                    state["current"] = version
                j.update(status="completed", phase="finished", version=version, applied=apply,
                         done=j["total"], updated_at=now())
                atomic_json(folder / "state.json", state)
        except Cancelled:
            pass  # On process shutdown the job remains recoverable.
        except Exception as exc:
            logging.getLogger(__name__).exception("Failed to render edit %s", job["id"])
            with self._lock(folder):
                state = state_for(folder, project)
                j = next(j for j in state["jobs"] if j["id"] == job["id"])
                if j["status"] != "cancelled":
                    j.update(status="failed", phase="failed", updated_at=now(),
                             error=str(exc) if isinstance(exc, EditError) else "导出出错，详细原因已记入服务日志")
                    atomic_json(folder / "state.json", state)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def _exec(self, args, update, *, output=None, timeout=1800):
        with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as capture:
            try:
                p = subprocess.Popen(list(map(str, args)), stdin=subprocess.DEVNULL,
                                     stdout=output if output is not None else capture, stderr=errors)
            except FileNotFoundError:
                raise EditError("服务器剪辑工具尚未安装") from None
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        p.wait(timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        update()
                        if time.monotonic() >= deadline:
                            raise EditError("素材处理超时")
                if p.returncode:
                    errors.seek(max(0, errors.tell() - 1000))
                    logging.getLogger(__name__).warning("Media tool: %s", errors.read().decode(errors="replace"))
                    raise EditError("媒体工具无法处理该素材，请检查素材是否完整")
                capture.seek(0)
                return capture.read()
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()

    def _probe(self, path, update):
        args = [self.ffprobe, "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
                PRIVATE_FORMATS, "-show_streams", "-show_format", "-show_data_hash", "sha256", "-of", "json", path]
        return json.loads(self._exec(args, update, timeout=60))

    def _render(self, scratch, project, clips, update, style):
        rows, total_frames = [], 0
        observed = {}
        def source(token):
            path = self._resolve(project, token)
            if path not in observed:
                stat = path.stat()
                observed[path] = ((stat.st_size, stat.st_mtime_ns, stat.st_ino), self._probe(path, update))
            return path, observed[path][1]

        for clip in clips:
            video, info = source(clip["media_id"])
            v = next((s for s in info["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
            if not v or min(v.get("width", 0), v.get("height", 0)) < 2 or max(v["width"], v["height"]) > 8192:
                raise EditError("素材缺少可用的视频画面")
            try:
                duration = Fraction(str(v.get("duration") or info["format"]["duration"]))
                fps = Fraction(v["avg_frame_rate"])
                if duration <= 0 or duration > MAX_SECONDS or fps <= 0:
                    raise ValueError
                frames = int(duration * FPS + Fraction(1, 2))
            except (ValueError, ZeroDivisionError, KeyError):
                raise EditError("无法读取片段的有效时长或帧率") from None
            start = sec_to_frame(clip["in_s"])
            end = frames if clip["out_s"] is None else sec_to_frame(clip["out_s"])
            if not 0 <= start < end <= frames:
                raise EditError("剪点超出片段范围，请刷新素材时长")
            if style == "dialogue" and start == 0 and end == frames:
                start, end, clip = dialogue_cut(video, source(clip["audio_id"])[0] if clip["audio_id"] else None, frames, clip, update)
            total_frames += end - start
            if total_frames > MAX_SECONDS * FPS:
                raise EditError("单次剪辑的总时长上限为 60 分钟")
            audio, audioinfo = source(clip["audio_id"]) if clip["audio_id"] else (video, info)
            a = next((s for s in audioinfo["streams"] if s["codec_type"] == "audio"), None)
            if clip["audio_id"] and not a:
                raise EditError("片段绑定了缺少音轨的音频素材")
            rows.append((clip, video, v, audio, a, start, end, frames))
        first = rows[0][2]
        def rotation(v):
            return int(next((side["rotation"] for side in v.get("side_data_list", []) if "rotation" in side), 0)) % 360
        width, height = first["width"], first["height"]
        if rotation(first) % 180:
            width, height = height, width
        width, height = width // 2 * 2, height // 2 * 2
        def signature(v):
            fields = ("codec_name", "extradata_hash", "width", "height", "pix_fmt", "time_base", "sample_aspect_ratio",
                      "color_space", "color_transfer", "color_primaries", "color_range")
            return tuple(v.get(key) for key in fields)
        fast = all(start == 0 and end == frames and v.get("codec_name") == "h264"
                   and v.get("extradata_hash") and v.get("pix_fmt") == "yuv420p" and not rotation(v)
                   and Fraction(v["avg_frame_rate"]) == FPS and v.get("nb_frames") == str(frames)
                   and signature(v) == signature(first) for _, _, v, _, _, start, end, frames in rows)

        if not fast:
            scale = min(1, MAX_LONG_EDGE / max(width, height), MAX_SHORT_EDGE / min(width, height))
            width = max(2, int(width * scale) // 2 * 2)
            height = max(2, int(height * scale) // 2 * 2)
        # One asynchronous CPU export at a time. Guard against a known space
        # shortfall before decoding PCM and keep codec thread counts bounded.
        minimum_space = total_frames * SAMPLES * 4 + 8 * 1024 * 1024
        if shutil.disk_usage(scratch).free < minimum_space:
            raise EditError("服务器临时空间不足，无法容纳本次剪辑的原生音轨")
        common = [self.ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", "-filter_threads", "2"]
        def inputargs(p):
            return ["-protocol_whitelist", "file", "-format_whitelist", PRIVATE_FORMATS, "-threads", "2", "-i", p]

        playlist = ["ffconcat version 1.0"]
        timeline = []
        with (scratch / "audio.s16").open("wb") as pcm:
            for i, (clip, video, v, audio, a, start, end, frames) in enumerate(rows):
                update("assembling", i)
                count = end - start
                part = scratch / f"part{i:04d}.mp4"
                if fast:
                    # Strip the embedded AAC track before concatenation. Older
                    # concat demuxers otherwise pick up its negative priming DTS
                    # and shift the first displayed picture by one AAC packet.
                    self._exec(common + inputargs(video) + ["-map", "0:"+str(v["index"]), "-an", "-c:v", "copy",
                               "-video_track_timescale", "24000", "-map_metadata", "-1", part], update)
                else:
                    vf = (f"fps={FPS},trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,"
                          f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                          f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
                    self._exec(common + inputargs(video) + ["-map", "0:" + str(v["index"]), "-vf", vf, "-an",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                               "-threads", "2", "-x264-params", "rc-lookahead=10:sync-lookahead=0:lookahead_threads=1",
                               "-map_metadata", "-1", part], update)
                playlist += [f"file {part.name}", f"duration {count / FPS:.9f}"]
                before = pcm.tell()
                wanted = count * SAMPLES * 4
                if a:
                    filt = [f"aresample={RATE}", "aformat=sample_fmts=s16:channel_layouts=stereo"]
                    if not clip["audio_id"]:
                        delta = round((float(a.get("start_time") or 0) - float(v.get("start_time") or 0)) * RATE)
                        if delta > 0:
                            filt.append(f"adelay={delta}S:all=1")
                        elif delta < 0:
                            filt.append(f"atrim=start_sample={-delta}")
                    filt += [f"atrim=start_sample={start*SAMPLES}:end_sample={end*SAMPLES}"]
                    pcm.flush()
                    self._exec(common + inputargs(audio) + ["-map", f"0:{a['index']}", "-vn", "-af", ",".join(filt),
                               "-ac", "2", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"], update, output=pcm)
                    missing = wanted - (pcm.tell() - before)
                    if missing < 0 or missing > SAMPLES * 4 or missing == wanted:
                        raise EditError("音轨长度未覆盖所选画面")
                else:
                    missing = wanted
                remaining = missing
                while remaining:
                    step = min(remaining, 262144)
                    pcm.write(bytes(step))
                    remaining -= step
                timeline.append({**clip, "in_s": start / FPS, "out_s": end / FPS, "frames": count,
                                 "source_frames": frames, "audio_source": "native_pcm" if clip["audio_id"] else
                                 "embedded" if a else "silent", "padding_samples": missing // 4 if a else 0})
        (scratch / "parts.ffconcat").write_text("\n".join(playlist) + "\n")
        update("muxing", len(timeline))
        # The encoded picture packets must fit once more in the final MP4.
        needed = sum(part.stat().st_size for part in scratch.glob("part*.mp4")) + total_frames * 1000
        if shutil.disk_usage(scratch).free < needed:
            raise EditError("服务器空间不足以封装新版本")
        result = scratch / "export.mp4"
        self._exec(common + ["-protocol_whitelist", "file", "-format_whitelist", "concat,mov", "-f", "concat",
                   "-safe", "1", "-i", scratch / "parts.ffconcat", "-f", "s16le", "-ar", str(RATE), "-ac", "2",
                   "-i", scratch / "audio.s16", "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                   "-b:a", "192k", "-threads:a", "1", "-movflags", "+faststart", "-map_metadata", "-1", result], update)
        update("verifying", len(timeline))
        final = self._probe(result, update)
        video = next(s for s in final["streams"] if s["codec_type"] == "video")
        audio = next(s for s in final["streams"] if s["codec_type"] == "audio")
        tolerance = Fraction(1, 1000)
        duration = Fraction(total_frames, FPS)
        if any(abs(Fraction(stream.get("start_time") or 0)) > tolerance for stream in (video,audio)):
            raise EditError("导出的音轨与画面起点不一致")
        if int(video.get("nb_frames") or 0) != total_frames or abs(Fraction(video["duration"]) - duration) > tolerance:
            raise EditError("导出的视频帧数或时长与时间线不一致")
        if abs(Fraction(audio["duration"]) - duration) > tolerance or int(audio["sample_rate"]) != RATE:
            raise EditError("导出的音轨与画面时长不一致")
        for path, (identity, _) in observed.items():
            stat = path.stat()
            if (stat.st_size, stat.st_mtime_ns, stat.st_ino) != identity:
                raise EditError("剪辑期间原素材发生了变化，请刷新后再导出")
        return {"frames": total_frames, "seconds": float(duration), "fps": FPS, "width": width, "height": height,
                "audio_rate": RATE, "style": style, "video_mode": "stream_copy" if fast else "frame_accurate", "clips": timeline}
