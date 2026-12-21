"""Read-only library of R³ productions.

Media ids are a per-project allowlist. A browser never supplies a filesystem path.
Only the projected fields are exposed; raw model calls, configurations and private
run receipts stay on the production server.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from editions import editions



IMAGE = {'.png', '.jpg', '.jpeg', '.webp'}
VIDEO = {'.mp4', '.webm', '.mov'}
AUDIO = {'.wav', '.m4a', '.mp3', '.flac'}
SAFE_ID = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9._-]{0,159}$')
HOST_PATH = re.compile(r'(?:/mnt/|/Users/|/home/|/data/|/private/|/tmp/|/root/|(?i:file)://|[A-Za-z]:\\)[^\s\u3000，。；\]）]+')
FINISHED = {'completed', 'completed_with_warnings', 'verified', 'finished', 'delivered', 'success'}

def _map(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _text(value, limit=2000):
    return HOST_PATH.sub('…', value[:limit]).strip() if isinstance(value, str) else ''


def _num(value):
    return value if type(value) in (int, float) and math.isfinite(value) else 0


def _public_time(value):
    if type(value) in (int,float) and math.isfinite(value):
        return value
    return _text(value,100) or None


def _public_cut(row, duration):
    cut = {'time':_public_time(row.get('time_s')), 'observation':_text(row.get('observation'),460)}
    window = row.get('time_range_s')
    if (isinstance(window,list) and len(window)==2 and all(type(x) in (int,float) for x in window)
            and 0 <= window[0] <= window[1] <= duration):
        cut['time_range'] = window
    planned = row.get('planned_time_s')
    if type(planned) in (int,float) and 0 <= planned <= duration:
        cut['planned_time'] = planned
    return cut


def _embedded_audio(receipt):
    streams=receipt.get('audio_streams')
    if type(streams) is int and streams>=0:
        return streams>0
    if isinstance(streams,list):
        return bool(streams)
    return None



def _read(path):
    try:
        with path.open(encoding='utf-8') as stream:
            return _map(json.load(stream))
    except (OSError, UnicodeError, ValueError):
        return {}


def _jsonlines(path):
    try:
        with path.open(encoding='utf-8') as stream:
            for line in stream:
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    yield value
    except (OSError, UnicodeError):
        return


def _stamp(path):
    try:
        s = path.stat()
        return (s.st_mtime_ns, s.st_size)
    except OSError:
        return (0, 0)


def _slug(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _running(run):
    identity = _read(run/'process.json')
    pid = identity.get('pid')
    if type(pid) is not int or pid <= 0 or not identity.get('start_ticks') or not identity.get('argv'):
        return None
    if not Path('/proc/self/stat').exists():
        return None
    process = Path('/proc') / str(pid)
    try:
        fields = (process/'stat').read_text().rsplit(')', 1)[1].split()
        args = [os.fsdecode(x) for x in (process/'cmdline').read_bytes().split(b'\0') if x]
        return fields[0] != 'Z' and fields[19] == str(identity['start_ticks']) and args == identity['argv']
    except (OSError, IndexError, UnicodeError):
        return False


def _status(value, live, stop_marker=False):
    if value in FINISHED:
        return 'completed'
    if stop_marker:
        return 'stopping' if live is True else 'stopped'
    if value in ('running', 'started', 'in_progress'):
        return 'stopped' if live is False else value if live is None else 'running'
    if value in ('needs_review','draft/needs_review'):
        return 'needs_review'
    if 'pause' in value or 'stop' in value or 'cancel' in value:
        return 'stopped'
    if 'fail' in value or 'error' in value or value.startswith('needs_'):
        return 'failed'
    return value or 'unknown'


@dataclass(frozen=True)
class _Entry:
    id: str
    root: Path
    category: str
    method: str = 'R³'
    film: str = ''
    title: str = ''
    duration: float = 0
    count: int = 0
    digest: str = ''
    case: str = ''


class Catalog:
    def __init__(self, runs_roots, *, jobs_dir=None, posters=None, ops_root=None):
        self.runs_roots = [Path(p).resolve() for p in runs_roots]
        self.ops_root = Path(ops_root).resolve() if ops_root else None
        self.jobs_dir = Path(jobs_dir).resolve() if jobs_dir else None
        self.posters = Path(posters).resolve() if posters else None
        self._lock = threading.RLock()
        self._entries = {}
        self._summaries = {}
        self._details = OrderedDict()
        self._media = {}
        self._parent_proofs = {}
        self._inputs = ({}, None)
        self._next_discovery = 0

    @classmethod
    def from_server(cls,base,jobs_dir=None,results_root=None):
        return cls([Path(jobs_dir).parent/'runs'],jobs_dir=jobs_dir)

    def _discover(self, force=False):
        if not force and time.monotonic() < self._next_discovery:
            return
        entries = {}
        def run_entry(run, ident):
            if not SAFE_ID.fullmatch(ident) or run.is_symlink() or not run.is_dir():
                return
            if not any((run/name).is_file() for name in ('state.json', 'preflight.json', 'delivery/technical.json')):
                return
            if ident in entries:
                ident = ident + '-' + _slug(str(run.parent))
            category = '制作项目'
            entries[ident] = _Entry(ident, run, category)
        for root in self.runs_roots:
            for run in sorted(root.glob('*')) if root.is_dir() else []:
                run_entry(run, run.name)
        if self.jobs_dir:
            for run in sorted(self.jobs_dir.glob('*/run')):
                run_entry(run, run.parent.name)
        self._entries = entries
        self._next_discovery = time.monotonic() + 15

    @staticmethod
    def _file(root, value, suffixes):
        if not isinstance(value, (str, Path)) or not value:
            return None
        try:
            path = (root / value).resolve(strict=True)
            if path.suffix.lower() in suffixes and root in path.parents and path.is_file() and path.stat().st_size:
                return path
        except (OSError, RuntimeError, ValueError):
            pass
        return None

    def _register(self, entry, value, suffixes, *, root=None):
        root = entry.root if root is None else root
        path = self._file(root, value, suffixes)
        if path is None:
            return None
        scope = str(root)
        key = hashlib.sha256(f'{entry.id}\0{scope}\0{path.relative_to(root)}'.encode()).hexdigest()[:32]
        token = _slug(entry.id) + key
        self._media[token] = (entry.id, root, path, suffixes)
        return token

    def resolve_media(self, token, project_id=None):
        if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{44}', token):
            return None
        with self._lock:
            binding = self._media.get(token)
            if binding is None:
                self._discover()
                project = next((k for k in self._entries if _slug(k)==token[:12]),None)
                if not project or (project_id is not None and project_id != project):
                    return None
                self.detail(project)
                binding = self._media.get(token)
            if not binding or (project_id is not None and project_id != binding[0]):
                return None
            # replaced with a symlink after list/detail populated the catalog.
            return self._file(binding[1],binding[2],binding[3])

    def resolve_for(self, project_id, token):
        return self.resolve_media(token, project_id=project_id)


    def _state_stamp(self, e):
        if e.film:
            return (_stamp(e.root/e.film),e.title,e.count,e.digest,e.duration)
        return tuple(_stamp(e.root/f) for f in ('state.json','delivery/technical.json','report.json','process.json','STOP','delivery/score/receipt.json','delivery/correction/technical.json','delivery/correction/final.mp4'))

    def _poster(self, e, sha):
        if self.posters and re.fullmatch('[a-f0-9]{64}', sha or ''):
            for poster in self.posters.glob(f'*_{sha}.jpg'):
                return self._register(e,poster,IMAGE,root=self.posters)
        return None

    def _corrected(self, e):
        folder=e.root/'delivery/correction'
        if not (folder/'technical.json').is_file():return {}
        tech=_read(folder/'technical.json')
        original=_read(e.root/'delivery/technical.json')
        if not (tech.get('verified') is True and tech.get('production_complete') is True
                and tech.get('supersedes_sha256') and tech['supersedes_sha256']==original.get('sha256')
                and tech.get('fps')==24 and tech.get('audio_streams')==1 and tech.get('video_streams')==1
                and tech.get('path')==str(folder/'final.mp4') and self._file(e.root,tech['path'],VIDEO)
                and (folder/'final.mp4').stat().st_size==tech.get('bytes')):return {}
        for patch in _map(tech.get('replacements')).values():
            if not isinstance(patch,dict):return {}
            for kind,suffix in [('path',VIDEO),('audio_path',AUDIO)]:
                path=self._file(e.root,patch.get(kind),suffix)
                if not path or folder not in path.parents:return {}
        return tech

    def _summary(self,e):
        stamp = self._state_stamp(e)
        cached = self._summaries.get(e.id)
        if cached and cached[0] == stamp:
            summary = cached[1]
            if summary['raw_status'] not in ('running','started','in_progress'):
                return summary
            # The state timestamp can remain unchanged when an operator kills a runner.
            return {**summary,'status':_status(summary['raw_status'],_running(e.root),summary['stop_marker'])}
        root = e.root
        tech = _read(root/'delivery/technical.json') if not e.case else {}
        statefile=root/'state.json'; state={}; raw=''
        try:
            with statefile.open('rb') as stream:
                head = stream.read(4096)
            matched=re.search(rb'"status"\s*:\s*"([a-zA-Z0-9_./-]{1,100})"',head)
            raw=matched[1].decode() if matched else ''
        except OSError:
            pass
        src=root/'delivery/sources.txt'
        if raw in FINISHED and src.is_file():
            with src.open(encoding='utf-8',errors='replace') as stream:
                count=sum(1 for line in stream if line.startswith('file '))
            total=count; current={'stage':'delivery'}; first=None
        else:
            state=_read(statefile); raw=_text(state.get('status'),90) or raw
            selected=_rows(state.get('selected')); count=len(selected); plan=_map(state.get('plan'))
            total=len(_rows(plan.get('clips'))); current=_map(state.get('current'))
            first=_map(selected[0].get('receipt')).get('path') if selected else None
        script=_latest_script(root)
        plan=_map(state.get('plan'))
        title=_text(script.get('title') or plan.get('title'),160)
        if not title:
            title=_text(_read(root/'artifacts/initial_plan.json').get('title'),160)
        if self.jobs_dir:
            submission = _read(self.jobs_dir/e.id/'job.json')
            title=_text(submission.get('title'),160) or title
        title=title or e.id
        mix = _read(root/'delivery/score/receipt.json')
        if mix.get('status') == 'mixed' and self._file(root, mix.get('path'), VIDEO):
            tech = mix
        tech = self._corrected(e) or tech
        film = self._register(e,tech.get('path') or root/'delivery/final.mp4',VIDEO) if raw in FINISHED or (root/'report.json').is_file() else None
        poster=self._poster(e,tech.get('sha256'))
        # Prefer a real film frame for a thumbnail, before a reference image.
        playable=film or self._register(e,first,VIDEO)
        preview_take=None
        if not playable:
            for clip_id,attempts in _map(state.get('candidates')).items():
                if not isinstance(clip_id,str) or not SAFE_ID.fullmatch(clip_id):
                    continue
                for candidate in _rows(attempts):
                    number=candidate.get('take')
                    if type(number) is not int or number<1:
                        continue
                    playable=self._register(e,_map(candidate.get('receipt')).get('path'),VIDEO)
                    if playable:
                        preview_take={'clip_id':clip_id,'take':number}
                        break
                if playable:
                    break
        stage=current.get('stage') or raw
        stop_marker=(root/'STOP').is_file()
        summary=dict(id=e.id,title=title,status=_status(raw or 'preflight',_running(root) if raw in ('running','started','in_progress') or stop_marker else None,stop_marker),
            raw_status=raw or 'preflight',stage=_text(stage,180),selected=count,total=total,
            updated=(stamp[0][0] or _stamp(root/'preflight.json')[0])/1e9,category=e.category,method=e.method,
            cover=poster,poster_source=playable,playable=bool(playable),final=film,seconds=_num(tech.get('seconds')),case='')
        if film and raw in FINISHED:
            quality=_read(root/'report.json').get('quality_status')
            summary['review_pending']=raw=='completed_with_warnings' or quality in ('draft/needs_review','needs_review')
        if preview_take:
            summary['candidate_preview']=preview_take
        group,variant,group_key=self._group(e)
        summary.update(group=group or summary['title'],variant=variant,group_key=group_key or e.id,
            stop_marker=bool(not e.film and (e.root/'STOP').is_file()))
        self._summaries[e.id]=(stamp,summary)
        return summary

    def _group(self,e):
        return '', e.category, e.id

    def get(self, project_id):
        with self._lock:
            self._discover()
            entry=self._entries.get(project_id)
            return dict(self._summary(entry)) if entry else None

    def list(self):
        with self._lock:
            self._discover()
            return sorted((dict(self._summary(e)) for e in self._entries.values()),key=lambda s:(s['updated'],s['id']),reverse=True)

    def screening_library(self):
        latest = {}
        for row in self.list():
            if row['status'] == 'completed' and row.get('final'):
                key = unicodedata.normalize('NFKC', row['title']).strip().strip('《》').strip().casefold()
                latest.setdefault(key or row['id'], row)
        return list(latest.values())

    def detail(self, project_id):
        with self._lock:
            self._discover()
            if project_id not in self._entries:
                self._discover(force=True)
            e = self._entries.get(project_id)
            if e is None:
                return None
            summary = self._summary(e)
            stamp = self._state_stamp(e)
            key = (e.id, stamp)
            if key in self._details:
                self._details.move_to_end(key)
                cached=self._details[key]
                # Worker events can arrive while a long candidate is in flight
                # and the planning/selection state has not been rewritten.
                if summary['raw_status'] in ('running','started','in_progress') and not e.film:
                    cached['events']=_events(e.root/'events.jsonl')
                return {**cached,**summary}
            detail = self._run_detail(e)
            def register_version(root,path):
                # Verify even internally attributed versions against their narrower delivery directory.
                if not self._file(root,path,VIDEO):
                    return None
                return self._register(e,path,VIDEO,root=e.root if root.is_relative_to(e.root) else root)
            detail['versions']=editions(e,summary,self.ops_root,register_version)
            correction=self._corrected(e) if not e.film else {}
            if correction and summary.get('final'):
                for item in detail['versions']:item['default']=False
                detail['versions'].insert(0,dict(label='交付成片',kind='master',video=summary['final'],
                    seconds=summary['seconds'],clips=summary['selected'],source='逐段复核与合成记录',default=True))
            group_key=summary['group_key']
            related=[]
            for other in self._entries.values():
                if other.id!=e.id and self._group(other)[2]==group_key:
                    row=self._summary(other)
                    related.append({k:row.get(k) for k in ('id','title','variant','category','method','updated')})
            detail['related']=sorted(related,key=lambda row:row['updated'],reverse=True)
            self._details[key]=detail
            while len(self._details)>12:
                self._details.popitem(last=False)
            return {**detail,**summary}

    def evidence(self, project_id, clip_id, take):
        """Small evidence projection for one candidate; no new reviews are requested."""
        if not isinstance(clip_id,str) or not SAFE_ID.fullmatch(clip_id):
            return None
        if type(take) is not int or not 1 <= take <= 100:
            return None
        with self._lock:
            self._discover()
            e = self._entries.get(project_id)
            if not e:
                return None
            state = _read(e.root/'state.json')
            rows = _rows(_map(state.get('candidates')).get(clip_id))
            selected = next((s for s in _rows(state.get('selected')) if _map(s.get('clip')).get('id')==clip_id),{})
            picked = selected.get('take') == take
            candidate = next((c for c in rows if c.get('take')==take), None)
            if not candidate and picked:
                candidate = selected
            if not candidate:
                return None
            receipt = _map(candidate.get('receipt'))
            parent,sources = self._parent_sources(e)
            token,_ = self._selected_media(e,receipt,parent,sources)
            video = self.resolve_for(project_id,token) if token else None
            result = {'id':project_id,'clip_id':clip_id,'take':take,'picked':picked,
                      'route':None,'planned_angles':[],'cut_observation':None,'speech':None,
                      'checks':[],'review_binding':'unavailable','selection':None}
            submitted_angles = []
            if video is not None and video.name=='viewing.mp4':
                request=video.parent/'request.json'
                submitted=video.parent/'submitted.json'
                original=video.parent/'receipt.json'
                if (submitted.is_file() and all(not f.is_symlink() for f in (request,submitted,original))
                        and receipt.get('sha256') and _read(original).get('sha256')==receipt['sha256']):
                    issued_request=_read(request)
                    mode=issued_request.get('task')
                    if mode in ('ref2va','fl2va','t2va','i2va','i2v','t2v'):
                        result['route']=mode
                        binding_file=video.parent/'cast_binding_contract.json'
                        issued_binding=_read(binding_file) if not binding_file.is_symlink() else {}
                        prompt=issued_request.get('prompt')
                        if (video.parent.name==f'{clip_id}_take_{take}' and issued_binding
                                and issued_binding==candidate.get('binding_contract') and isinstance(prompt,str)
                                and hashlib.sha256(prompt.encode('utf-8','surrogatepass')).hexdigest()==issued_binding.get('caption_sha256')):
                            submitted_angles=_rows(issued_binding.get('camera_segments'))
            clip=_map(candidate.get('source_clip')) or (_map(selected.get('clip')) if picked else {})
            angles=submitted_angles or _rows(clip.get('camera_segments'))
            if angles:
                result['angle_basis']='submitted' if submitted_angles else 'storyboard'
            for camera in angles:
                angle={'camera':_text(camera.get('camera'),200),'action':_text(camera.get('action'),300)}
                start,end=camera.get('start_frame'),camera.get('end_frame')
                if submitted_angles and type(start) is int and type(end) is int and 0 <= start < end:
                    angle.update(start_frame=start,end_frame=end)
                result['planned_angles'].append(angle)
            review=_map(candidate.get('review'))
            if picked:
                record=_map(selected.get('selection_record'))
                result['selection']={'reason':_text(record.get('selection_reason'),1200),
                                     'stop':_text(record.get('stop_reason'),100)}
            observed=_map(review.get('blind_asr')) or _map(receipt.get('native_blind_speech'))
            observed_digest=observed.get('source_audio_sha256')
            if (observed_digest and receipt.get('audio_sha256')==observed_digest
                    and observed.get('target_dialogue_supplied') is False and isinstance(observed.get('text'),str)):
                result['speech']={'text':_text(observed['text'],1200),'status':_text(observed.get('status'),60),
                                  'source':'blind_asr_on_native_audio'}
            if not review:
                return result
            media_sha=review.get('media_sha256')
            audio_sha=review.get('audio_sha256')
            if (media_sha and media_sha!=receipt.get('sha256')) or (audio_sha and audio_sha!=receipt.get('audio_sha256')):
                result['review_binding']='mismatch'
                return result
            result['review_binding']='matched' if media_sha and audio_sha else 'candidate_record'
            opinions=_map(review.get('opinions'))
            for kind in ('visual','audio','speech','audiovisual'):
                opinion=_map(opinions.get(kind))
                for name,check in _map(opinion.get('checks')).items():
                    if not isinstance(check,dict):continue
                    result['checks'].append({'kind':kind,'name':_text(name,100),'status':_text(check.get('status'),60),
                        'observation':_text(check.get('observation'),720),'time':_public_time(check.get('time_s'))})
            cuts=_map(_map(opinions.get('visual')).get('cut_observation'))
            if cuts:
                fps, frames = _num(receipt.get('fps')), _num(receipt.get('frames'))
                duration = frames/fps if fps > 0 and frames > 0 else _num(receipt.get('seconds'))
                result['cut_observation']={'status':_text(cuts.get('status'),80),'summary':_text(cuts.get('summary'),650),
                    'cuts':[_public_cut(c,duration) for c in _rows(cuts.get('cuts'))[:15]]}
            return result

    def _parent_sources(self, e):
        """Import only explicitly linked, already delivered shots from a verified parent."""
        repair = _map(_read(e.root/'config.json').get('selective_repair'))
        parent = repair.get('parent_run')
        digest = repair.get('parent_report_sha256')
        if not isinstance(parent, str) or not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}',digest):
            return None, set()
        parent = Path(parent)
        if parent.parent != e.root.parent or parent == e.root or parent.is_symlink() or parent.parent not in self.runs_roots:
            return None, set()
        if self.jobs_dir and parent.parent == self.jobs_dir.parent/'runs':
            return None, set()
        report, sources = parent/'report.json', parent/'delivery/sources.txt'
        if report.is_symlink() or sources.is_symlink():
            return None, set()
        key = (e.id, parent, digest, _stamp(report), _stamp(sources))
        if key not in self._parent_proofs:
            try:
                hash_ = hashlib.sha256()
                with report.open('rb') as stream:
                    for block in iter(lambda:stream.read(1024*1024), b''):
                        hash_.update(block)
                if hash_.hexdigest() != digest:
                    return None, set()
                with sources.open(encoding='utf8') as stream:
                    files = {line.strip()[6:-1] for line in stream if line.startswith("file '") and line.rstrip().endswith("'")}
            except (OSError, UnicodeError):
                return None, set()
            self._parent_proofs[key] = files
        return parent, self._parent_proofs[key]

    def _selected_media(self, entry, rec, parent, sources):
        v = self._register(entry,rec.get('path'),VIDEO)
        a = self._register(entry,rec.get('audio_path'),AUDIO)
        if v or parent is None or not isinstance(rec.get('path'),str) or rec['path'] not in sources:
            return v,a
        p = self._file(parent,rec['path'],VIDEO)
        if not p or p.name != 'viewing.mp4' or p.parent.parent != parent/'media/videos':
            return v,a
        source = _read(p.parent/'receipt.json')
        if source.get('path') == rec['path'] and source.get('sha256') and source['sha256'] == rec.get('sha256'):
            v = self._register(entry,p,VIDEO,root=parent)
            audio = p.parent/'native_audio.wav'
            if str(audio) == rec.get('audio_path') == source.get('audio_path') and source.get('audio_sha256') and source['audio_sha256'] == rec.get('audio_sha256'):
                a = self._register(entry,audio,AUDIO,root=parent)
        return v,a


    def _run_detail(self,e):
        root=e.root
        j=_read(root/'state.json'); plan=_map(j.get('plan')) or _read(root/'artifacts/initial_plan.json')
        selected={c['clip']['id']:c for c in _rows(j.get('selected')) if isinstance(_map(c.get('clip')).get('id'),str)}
        planned={c['id']:c for c in _rows(plan.get('clips')) if isinstance(c.get('id'),str)}
        corrections=_map(self._corrected(e).get('replacements'))
        candidates=_map(j.get('candidates')); shots=[]
        parent,sources=self._parent_sources(e)
        for ident in dict.fromkeys([*selected,*planned,*candidates]):
            row=selected.get(ident,{})
            clip=_map(row.get('clip')) or planned.get(ident,{})
            corrected = _map(corrections.get(ident))
            rec=corrected or _map(row.get('receipt'))
            selected_video,selected_audio=self._selected_media(e,rec,parent,sources)
            takes=[]
            for cand in _rows(candidates.get(ident)):
                receipt=_map(cand.get('receipt')); number=cand.get('take'); quality=_map(cand.get('quality'))
                take_video,take_audio=self._selected_media(e,receipt,parent,sources)
                takes.append(dict(number=number,video=take_video,
                    audio=take_audio,embedded_audio=_embedded_audio(receipt),seconds=_num(receipt.get('seconds')),
                    picked=bool(not corrected and row and row.get('take')==number),reviewed=bool(cand.get('review')),
                    accepted=quality.get('ok') if isinstance(quality.get('ok'),bool) else None))
            dialogue=[{'speaker':_text(x.get('speaker'),80),'text':_text(x.get('text'),1000)} for x in _rows(clip.get('dialogue'))]
            shots.append(dict(id=_text(ident,160),title=_text(clip.get('title'),160) or ident,
                scene=_text(clip.get('scene'),200),action=_text(clip.get('action')),dialogue=dialogue,
                video=selected_video,audio=selected_audio,embedded_audio=_embedded_audio(rec),
                seconds=_num(rec.get('seconds') or clip.get('seconds')),frames=_num(rec.get('frames')),
                fps=_num(rec.get('fps')),take=None if corrected else row.get('take'),selected=bool(row),takes=takes))
        assets=[];seen=set()
        def asset(ident, name, role, file, *, approved=None):
            token=self._register(e,file,IMAGE|AUDIO)
            if token and token not in seen:
                seen.add(token);kind='image' if Path(file).suffix.lower() in IMAGE else 'audio'
                assets.append(dict(id=_text(ident,140),name=_text(name,160),role=_text(role,100),kind=kind,
                    media=token,image=token if kind=='image' else None,audio=token if kind=='audio' else None,accepted=approved))
        for ident, item in _map(j.get('assets')).items():
            spec=_map(_map(item).get('spec'))
            for version in _rows(_map(item).get('versions')):
                asset(ident,spec.get('name') or ident,spec.get('role'),version.get('path'),approved=version.get('feedback_accepted'))
        for file in sorted((root/'media/view_sets').glob('*/manifest.json')):
            m=_read(file);ident=_text(m.get('id'),100)
            asset(ident,f'{ident} · 设定图集','角色图集',_map(m.get('sheet')).get('path'))
            for angle,ref in _map(m.get('panels')).items():
                asset(ident,f'{ident} · {angle}','分视角',_map(ref).get('path'),approved=angle in (m.get('usable') or []))
        for file in sorted((root/'media/production_assets').glob('*bindings/*/manifest.json')):
            item=_read(file);ident=_text(item.get('asset_id'),120)
            asset(ident,ident,'镜头参考图',_map(item.get('selected')).get('path'),approved=item.get('accepted'))
        script=_latest_script(root); current=_map(j.get('current'))
        original_script=False
        if not script and parent and sources:
            script=_latest_script(parent)
            original_script=bool(script)
        story=dict(synopsis=_text(script.get('synopsis'),4000),screenplay=[{'title':('原制作剧本 · ' if original_script else '')+_text(s.get('title'),180),
            'action':_text(s.get('action'),7000),'purpose':_text(s.get('purpose'),1500)} for s in _rows(script.get('scenes'))])
        return dict(**story,shots=shots,assets=assets,events=_events(root/'events.jsonl'),pitches=self._pitches(root),
                    current={'stage':_text(current.get('stage'),180),'clip_id':_text(current.get('clip_id'),100),'take':_num(current.get('take'))},
                    selected_pitch=_text(_read(root/'artifacts/production_choice.json').get('selected'),80))

    @staticmethod
    def _pitches(root):
        doc=_read(root/'artifacts/production_pitches.json')
        return [{k:_text(x[k],1500) for k in ('id','title','logline','conflict','cost','protagonist_choice','premise') if k in x} for x in _rows(doc.get('pitches'))]


def _latest_script(root):
    for file in sorted((root/'artifacts').glob('screenplay_*.json'),reverse=True):
        if re.fullmatch(r'screenplay_\d+\.json',file.name):
            doc=_read(file)
            if doc:return doc
    return {}


def _events(file):
    try:
        with file.open('rb') as stream:
            size=stream.seek(0,2);stream.seek(max(0,size-128*1024))
            lines=stream.read().splitlines()
    except OSError:
        return []
    events=[]
    for line in reversed(lines):
        try: row=_map(json.loads(line))
        except (ValueError,UnicodeError):continue
        if row.get('kind') in ('clip_selected','status','stage_completed','model_completed','clip_started','local_stop','worker_started'):
            events.append(dict(time=_num(row.get('time')),kind=_text(row.get('kind'),80),stage=_text(row.get('stage') or row.get('name'),180),clip_id=_text(row.get('clip_id'),120),take=_num(row.get('take'))))
        if len(events)==18:break
    return list(reversed(events))
