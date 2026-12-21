"""A frame-addressed edit room. Published cuts keep one fixed sound master."""
from contextlib import contextmanager
from copy import deepcopy
from fractions import Fraction
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import wave

FPS = 24
RATE = 48000
INSTRUCTION = '这个反应多留半秒，台词照旧'


class CutError(ValueError):
    """An invalid edit, stale base version, or source that cannot verify."""


def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def write(p, data):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=p.parent, delete=False) as out:
        json.dump(data, out, indent=2, ensure_ascii=False, allow_nan=False)
        out.write('\n')
    os.replace(out.name, p)


def digest(p):
    h = hashlib.sha256()
    with Path(p).open('rb') as inp:
        for block in iter(lambda: inp.read(2**20), b''):
            h.update(block)
    return h.hexdigest()


def call(cmd):
    result = subprocess.run([str(x) for x in cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise CutError(Path(cmd[0]).name + ': ' + result.stderr.decode(errors='replace')[-1400:])
    return result.stdout


def tool(project, name):
    return str(Path(project['bin_dir']) / name) if project.get('bin_dir') else name


def probe(project, path):
    args = [tool(project,'ffprobe'),'-v','error','-select_streams','v:0','-show_entries',
            'stream=width,height,avg_frame_rate,r_frame_rate,nb_frames','-of','json',path]
    row = json.loads(call(args))['streams'][0]
    if Fraction(row['avg_frame_rate']) != FPS or Fraction(row['r_frame_rate']) != FPS:
        raise CutError('Editing requires constant 24 fps media: ' + Path(path).name)
    count = row.get('nb_frames')
    if not count or count == 'N/A':
        count = call([tool(project,'ffprobe'),'-v','error','-count_frames','-select_streams','v:0',
                      '-show_entries','stream=nb_read_frames','-of','csv=p=0',path]).strip()
    return int(count), [int(row['width']),int(row['height'])]


@contextmanager
def lock(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root/'edit.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def frame_hashes(project, path, vf=None):
    cmd = [tool(project,'ffmpeg'),'-nostdin','-v','error','-threads','2','-i',path,'-map','0:v:0','-an']
    if vf:
        cmd.extend(['-vf',vf])
    cmd += ['-pix_fmt','yuv420p','-threads','1','-f','framehash','-hash','sha256','-']
    rows = call(cmd).decode().splitlines()
    return [l.split(',')[-1].strip() for l in rows if l and not l.startswith('#')]


def audio_hash(project,path):
    raw = call([tool(project,'ffmpeg'),'-v','error','-i',path,'-map','0:a:0','-c:a','pcm_s16le',
                '-ac','2','-ar',str(RATE),'-f','hash','-hash','sha256','-'])
    return raw.decode().strip().split('=')[-1]


def geometry(project):
    w,h=project['canvas']
    return f'crop={w}:{h},setsar=1,format=yuv420p'


def batch(project, *args):
    return call([tool(project,'ffmpeg'),'-nostdin','-v','error','-y','-threads','2',*args])


def safe_id(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]{1,100}',value):
        raise CutError('Invalid shot identifier')
    return value


def eligibility(shots,index,frames=12):
    row=shots[index]
    if index+1 == len(shots):
        return '没有后继镜头可让出画面'
    nxt=shots[index+1]
    if row['out'] + frames > row['available']:
        return '当前镜头的真实尾部余量不足'
    if nxt['out'] - nxt['in'] <= frames:
        return '后继镜头过短'
    if nxt.get('protect_first'):
        return '后继镜头首帧受保护'
    for clip,a,b in ((row,row['out'],row['out']+frames),(nxt,nxt['in'],nxt['in']+frames)):
        if any(max(a,start)<min(b,end) for start,end in clip['speech_locks']):
            return '改动会覆盖需口型同步的画面'
    return None


def _status(root):
    if not (root/'current.json').is_file():
        return {'current':None,'versions':[], 'shots':[], 'comparison':None}
    current=read(root/'current.json')['current']
    meta=read(root/'versions'/current/'timeline.json')
    shots=meta['shots']
    versions=sorted((p.name for p in (root/'versions').glob('v[0-9]*') if p.name[1:].isdigit()),key=lambda s:int(s[1:]))
    return {'current':current, 'versions':versions, 'shots':[{'id':r['id'],'frames':r['out']-r['in'],
           'handle_after':r['available']-r['out'],'can_extend':eligibility(shots,i) is None,
           'reason':eligibility(shots,i)} for i,r in enumerate(shots)],
           'comparison':read(root/'versions'/current/'verification.json')}


def status(root):
    """An atomic read, safe while another editor is exporting."""
    return _status(Path(root))


def _encode_span(project,root,row):
    path=Path(row['path'])
    if digest(path)!=row['sha256']:
        raise CutError('Picture source changed: '+row['id'])
    cache=root/'spans';cache.mkdir(exist_ok=True)
    ident=hashlib.sha256(json.dumps([row['sha256'],row['in'],row['out'],project['canvas']], separators=(',',':')).encode()).hexdigest()
    stem=cache/ident
    if (stem/'verified.json').exists():
        v=read(stem/'verified.json')
        if digest(stem/'master.mkv')==v['master_sha256'] and digest(stem/'web.mp4')==v['web_sha256']:
            return stem,v['frames']
        raise CutError('Cached edit media changed')
    vf=f"trim=start_frame={row['in']}:end_frame={row['out']},setpts=PTS-STARTPTS," + geometry(project)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        d=Path(temp)
        # A lossless, normalized picture master permits a literal decoded end-frame check.
        batch(project,'-i',path,'-map','0:v:0','-an','-vf',vf,'-c:v','ffv1','-level','3','-g','1','-threads','4',d/'master.mkv')
        source=frame_hashes(project,path,vf)
        master=frame_hashes(project,d/'master.mkv')
        if source!=master or len(master)!=row['out']-row['in']:
            raise CutError('Lossless picture span differs from selected source: '+row['id'])
        batch(project,'-i',d/'master.mkv','-map','0:v:0','-an','-c:v','libx264','-preset','veryfast',
              '-qp','19','-g','1','-bf','0','-pix_fmt','yuv420p','-threads','4',
              '-x264-params','aq-mode=0:mbtree=0:rc-lookahead=0','-video_track_timescale','24000',d/'web.mp4')
        write(d/'verified.json',{'frames':master,'master_sha256':digest(d/'master.mkv'),'web_sha256':digest(d/'web.mp4')})
        os.replace(d,stem)
    return stem,master


def _render(project,root,temp,meta,parent):
    cuts=meta['shots'];n=sum(r['out']-r['in'] for r in cuts)
    sources=[];expected=[];protected=[]
    for r in cuts:
        if r['protect_first'] and r['in']!=0 or r['protect_last'] and r['out']!=r['available']:
            raise CutError('An edit would lose a protected endpoint: '+r['id'])
        asset,hashes=_encode_span(project,root,r)
        if r['protect_first']:
            protected.append({'shot':r['id'],'endpoint':'first','source_frame':0,'record_frame':len(expected),'decoded_sha256':hashes[0]})
        if r['protect_last']:
            protected.append({'shot':r['id'],'endpoint':'last','source_frame':r['available']-1,'record_frame':len(expected)+len(hashes)-1,'decoded_sha256':hashes[-1]})
        expected.extend(hashes);sources.append((asset,len(hashes)))
    for filename,out,sound,codec in [('master.mkv','master.mkv',root/'mix.wav','pcm_s16le'),
                                      ('web.mp4','preview.mp4',root/'sound.m4a','copy')]:
        listfile=temp/'list.ffconcat'
        lines=['ffconcat version 1.0']
        for folder,length in sources:
            ref=os.path.relpath(folder/filename,temp)
            lines+=["file '"+ref+"'",f'duration {length/FPS:.12f}']
        listfile.write_text('\n'.join(lines)+'\n')
        extra=['-movflags','+faststart','-video_track_timescale','24000'] if out.endswith('.mp4') else []
        batch(project,'-f','concat','-safe','0','-i',listfile,'-i',sound,'-map','0:v:0','-map','1:a:0',
              '-c:v','copy','-c:a',codec,*extra,temp/out)
    (temp/'list.ffconcat').unlink()
    observed=frame_hashes(project,temp/'master.mkv')
    if observed!=expected:
        raise CutError('The delivered picture has dropped or reordered a source frame')
    pcm=audio_hash(project,temp/'master.mkv')
    if pcm!=project['pcm_sha256'] or audio_hash(project,temp/'preview.mp4')!=project['preview_audio_sha256']:
        raise CutError('The export changed the fixed soundtrack')
    web_hashes=frame_hashes(project,temp/'preview.mp4')
    if len(web_hashes)!=n:
        raise CutError('The viewing export has the wrong length')
    verification={'frames':n,'rate':FPS,'pcm_sha256':pcm,'preview_audio_sha256':project['preview_audio_sha256'],
                  'master_sha256':digest(temp/'master.mkv'),'preview_sha256':digest(temp/'preview.mp4'),
                  'protected_endpoints':protected,'identical_pcm':True,
                  'actual_source_frames':True, 'changed_frames':None,'changed_range':None,'unchanged_frames':n}
    if parent:
        before=read(parent/'frames.json')
        if len(before['master'])!=n:
            raise CutError('Local edit changed the film duration')
        delta=[i for i,(a,b) in enumerate(zip(before['master'],observed)) if a!=b]
        web_delta=[i for i,(a,b) in enumerate(zip(before['web'],web_hashes)) if a!=b]
        cut=meta['edit']['old_cut']
        if any(i<cut or i>=cut+meta['edit']['frames'] for i in delta+web_delta):
            raise CutError('The edit changed a picture outside the requested interval')
        verification.update(changed_frames=len(delta),changed_range=[cut,cut+meta['edit']['frames']],
                            unchanged_frames=n-len(delta),web_changed_frames=len(web_delta))
    write(temp/'frames.json',{'master':observed,'web':web_hashes})
    write(temp/'timeline.json',meta);write(temp/'verification.json',verification)


def _publish(project,root,meta,parent=None):
    versions=root/'versions';versions.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=versions,prefix='export-') as tempdir:
        temp=Path(tempdir);_render(project,root,temp,meta,parent)
        os.replace(temp,versions/meta['version'])
    write(root/'current.json',{'current':meta['version']})


def _init(root,project,shots):
    with lock(root):
        if (root/'current.json').exists():
            return _status(root)
        for row in shots:
            safe_id(row['id'])
            if not 0<=row['in']<row['out']<=row['available']:
                raise CutError('Invalid edit range: '+row['id'])
        if not shots or len({r['id'] for r in shots})!=len(shots):
            raise CutError('An edit requires unique picture sources')
        n=sum(r['out']-r['in'] for r in shots)
        with wave.open(str(root/'mix.wav'),'rb') as w:
            if (w.getnframes(),w.getframerate(),w.getnchannels(),w.getsampwidth())!=(n*2000,RATE,2,2):
                raise CutError('The sound master must match the picture timeline at 48 kHz stereo')
        batch(project,'-i',root/'mix.wav','-map','0:a:0','-c:a','aac','-b:a','192k',root/'sound.m4a')
        project.update(pcm_sha256=audio_hash(project,root/'mix.wav'),preview_audio_sha256=audio_hash(project,root/'sound.m4a'))
        write(root/'project.json',project)
        target=root/'versions'/'v1'
        if target.is_dir():
            if read(target/'verification.json')['pcm_sha256']!=project['pcm_sha256'] or read(target/'timeline.json')['shots']!=shots:
                raise CutError('Prior baseline does not match this project')
            write(root/'current.json',{'current':'v1'})
        else:
            _publish(project,root,{'version':'v1','parent':None,'edit':None,'shots':shots})
        return _status(root)


def edit(root,shot_id,instruction,expected_version):
    """Extend this shot into its real handle; the following shot keeps its absolute picture/audio sync."""
    norm=''.join(c for c in instruction if c not in '，。,.!?！？ \t\n')
    if norm not in ('这个反应多留半秒台词照旧','反应多留半秒台词照旧','这个反应多留05秒台词照旧','holdthisreactionhalfasecondkeepdialogue'):
        raise CutError('支持指令：'+INSTRUCTION)
    root=Path(root);safe_id(shot_id)
    with lock(root):
        current=_status(root)
        existing=None
        for name in current['versions']:
            row=read(root/'versions'/name/'timeline.json')
            if row.get('parent')==expected_version and (row.get('edit') or {}).get('shot')==shot_id:
                existing=name;break
        if current['current']!=expected_version:
            if existing and current['current']==existing:
                return current
            raise CutError('剪辑版本已变化，请刷新后再试')
        if existing:
            write(root/'current.json',{'current':existing});return _status(root)
        base=root/'versions'/expected_version
        shots=deepcopy(read(base/'timeline.json')['shots'])
        index=next((i for i,r in enumerate(shots) if r['id']==shot_id),None)
        if index is None:raise CutError('找不到所选镜头')
        why=eligibility(shots,index)
        if why:raise CutError(why)
        cut=sum(r['out']-r['in'] for r in shots[:index+1])
        shots[index]['out']+=12;shots[index+1]['in']+=12
        version=f"v{max(int(n[1:]) for n in current['versions'])+1}"
        meta={'version':version,'parent':expected_version,'shots':shots,
              'edit':{'shot':shot_id,'frames':12,'old_cut':cut,'instruction':INSTRUCTION}}
        _publish(read(root/'project.json'),root,meta,base)
        return _status(root)


def checkout(root,version,expected_version):
    root=Path(root)
    with lock(root):
        s=_status(root)
        if version not in s['versions']:raise CutError('Unknown edit version')
        if s['current']==version:return s
        if s['current']!=expected_version:raise CutError('剪辑版本已变化，请刷新后再试')
        write(root/'current.json',{'current':version});return _status(root)


def _observed_silent_view(row):
    """A second observation can resolve a spurious transcript only inside the reviewed picture."""
    rec=row['receipt'];review=row.get('review') or {}
    if (row['clip'].get('dialogue') or not rec.get('sha256') or not rec.get('audio_sha256')
            or review.get('media_sha256')!=rec['sha256'] or review.get('audio_sha256')!=rec['audio_sha256']):
        return 0
    av=(review.get('opinions') or {}).get('audiovisual') or {}
    checks=av.get('checks') or {}
    if (av.get('status')=='observed' and
            (checks.get('speech_completeness') or {}).get('status')=='not_applicable' and
            (checks.get('unexpected_speech') or {}).get('status')=='clear'):
        return rec['frames']
    return 0


def _speech_locks(row,total):
    """Use native-audio observations; unknown speech timing conservatively locks picture."""
    receipt=row['receipt'];clip=row['clip']
    lines=clip.get('dialogue') or []
    obs=receipt.get('native_blind_speech',{})
    if obs.get('source_audio_sha256')!=receipt.get('source_sha256') or not isinstance(obs.get('vad'),list):
        return [[0,total]]
    result=[]
    for v in obs['vad']:
        if not isinstance(v,dict) or not all(isinstance(v.get(k),(int,float)) and math.isfinite(v[k]) for k in ('start','end')):
            return [[0,total]]
        if not 0<=v['start']<v['end']<=total/FPS+.05:return [[0,total]]
        result.append([max(0,math.floor(FPS*v['start'])-1),min(total,math.ceil(FPS*v['end'])+1)])
    reviewed=_observed_silent_view(row) if not obs['vad'] else 0
    for w in obs.get('words',[]):
        ts=w.get('timestamp') if isinstance(w,dict) else None
        if not isinstance(ts,(list,tuple)) or len(ts)!=2 or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in ts):
            return [[0,total]]
        if not 0<=ts[0]<=ts[1]<=total/FPS+.05:return [[0,total]]
        a=max(reviewed,math.floor(FPS*ts[0])-1);b=min(total,math.ceil(FPS*ts[1])+1)
        if a<b:result.append([a,b])
    if lines and not result:
        return [[0,total]]
    if str(obs.get('text','')).strip() and not obs.get('words') and not result:
        return [[reviewed,total]] if reviewed<total else []
    return result


def _mix_run(project, target, selections, score):
    """Apply one fixed edit-time soundtrack, using the same rounding as native assembly."""
    n=sum(r['receipt']['frames'] for r in selections)
    if score:
        batch(project,'-i',score,'-map','0:a:0','-af',f'aresample={RATE},apad=whole_len={n*2000},atrim=end_sample={n*2000}',
              '-ac','2','-c:a','pcm_s16le',target);return
    with wave.open(str(target),'wb') as w:
        w.setparams((2,2,RATE,0,'NONE','not compressed'))
        for row in selections:
            rec=row['receipt'];path=Path(rec['audio_path'])
            if digest(path)!=rec['audio_sha256']:raise CutError('Invalid native audio hash')
            pcm=batch(project,'-i',path,'-map','0:a:0','-ac','2','-ar',str(RATE),'-f','s16le','-')
            length=rec['frames']*2000*4
            if length-len(pcm)>1000*4:raise CutError('Native soundtrack too short')
            w.writeframes(pcm[:length].ljust(length,b'\0'))


def from_run(run,selections=None,*,output=None):
    """Open a film's cut room. Defaults to its final report; explicit selections must come from run state."""
    run=Path(run).resolve();root=Path(output).resolve() if output is not None else run/'delivery'/'edit_room'
    if output is not None and (root==run or run in root.parents or root in run.parents) and root!=run/'delivery'/'edit_room':
        raise CutError('Custom edit output cannot overwrite source run files')
    root.mkdir(parents=True,exist_ok=True)
    with (root/'initialization.lock').open('a') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        if (root/'current.json').is_file():
            base=read(root/'versions'/'v1'/'timeline.json')['shots']
            if not all(run in Path(p['path']).resolve().parents for p in base):
                raise CutError('This edit room belongs to a different source run')
            return _status(root)
        report=read(run/'report.json') if (run/'report.json').is_file() else {}
        if not report and selections is None:raise CutError('成片尚未完成')
        rows=report.get('clips') or selections
        if not rows:raise CutError('没有已选镜头')
        if selections is not None and not report:
            state=read(run/'state.json')
            if selections!=state.get('selected') or len(selections)!=len(state.get('plan',{}).get('clips',[])):
                raise CutError('Explicit selections must be the complete selected sequence for this run')
        cfg=read(run/'config.json')
        project={'bin_dir':str(cfg['media_bin']) if cfg.get('media_bin') else None,'fps':FPS}
        shots=[];tracks=[];cursor=0
        for row in rows:
            r=row['receipt'];clip=row['clip'];native=Path(r['source_path']).resolve()
            if run not in native.parents or digest(native)!=r['source_sha256']:
                raise CutError('Native selected picture is missing or changed')
            if _observed_silent_view(row):
                viewing=Path(r['path']).resolve()
                if run not in viewing.parents or digest(viewing)!=r['sha256']:
                    raise CutError('Reviewed viewing picture changed')
            audio=Path(r['audio_path']).resolve()
            if run not in audio.parents or digest(audio)!=r['audio_sha256']:
                raise CutError('Native selected sound is missing or changed')
            available,actual=probe(project,native);n=int(r['frames'])
            if n>available or r.get('fps')!=24:raise CutError('Invalid selected presentation frames')
            size=[int(r['width']),int(r['height'])]
            if min(size)<2 or any(x%2 for x in size) or any(x>y for x,y in zip(size,actual)):
                raise CutError('Selected raster cannot be reproduced from native source')
            if project.setdefault('canvas',size)!=size:raise CutError('Inconsistent selected canvas')
            req=native.parent/'request.json'
            if not req.is_file():raise CutError('Cannot establish source frame protection')
            request=read(req)
            first=last=False
            if request.get('task')=='fl2va':
                indices=[c.get('frame_index') for c in request.get('conditions',[])]
                first=0 in indices;last=-1 in indices
            cover=clip.get('shot_contract') or {}
            first=first or bool(cover.get('protect_first_frame'))
            last=last or bool(cover.get('protect_last_frame'))
            if last and n!=available:
                raise CutError('锚点镜头观看版已截掉原生末帧，先修复观看版再剪辑：'+clip['id'])
            shots.append({'id':safe_id(clip['id']),'path':str(native),'sha256':r['source_sha256'],'available':available,
                          'in':0,'out':n,'speech_locks':_speech_locks(row,available),'protect_first':first,'protect_last':last,
                          'reviewed_silent_frames':_observed_silent_view(row) if not (r.get('native_blind_speech') or {}).get('vad') else 0})
            tracks.append({'id':clip['id'],'path':r['audio_path'],'sha256':r['audio_sha256'],
                           'record_frames':[cursor,cursor+n],'source_frames':[0,n]})
            cursor+=n
        mix=None
        if report.get('post_score',{}).get('status')=='mixed':
            mix=run/'delivery/score/mix.wav'
            if not mix.is_file() or digest(mix)!=report['post_score'].get('mix_pcm_sha256'):
                raise CutError('Scored sound master changed')
        project['locked_audio_tracks']=tracks if not mix else [{'id':'final_mix','path':str(mix),
                'sha256':report['post_score']['mix_pcm_sha256'],'record_frames':[0,cursor],'source_frames':[0,cursor]}]
        _mix_run(project,root/'mix.wav',rows,mix)
        return _init(root,project,shots)
