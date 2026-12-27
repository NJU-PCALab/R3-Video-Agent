"""An append-only editing journal. A new edit never overwrites a native take."""
import datetime, json, math, os, subprocess, tempfile
from contextlib import contextmanager
from pathlib import Path
from worker import load,write,digest,fingerprint
from direct import ident,compile_clip
from review import resolve,run

@contextmanager
def _journal(root,write=False):
    # The directory lock survives replacing the journal and leaves read-only projects untouched.
    import fcntl
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        path=root/'decisions.jsonl'
        if write and path.is_symlink(): raise ValueError('Refusing to change a linked decisions.jsonl')
        try: data=path.read_bytes()
        except FileNotFoundError: data=b''
        yield path,data,fd
    finally: os.close(fd)

def _contains_event(line):
    # Old writers could glue a valid event to either end of an interrupted record.
    text=line.decode('utf-8','replace')
    decoder=json.JSONDecoder()
    for pos,char in enumerate(text):
        if char!='{': continue
        try: event,_=decoder.raw_decode(text,pos)
        except json.JSONDecodeError: continue
        if 'op' in event and 'clip' in event: return True
    return False

def _scan(data,recover=False):
    events=[]
    offset=0
    # Split bytes so Unicode line separators inside a note stay inside its JSON string.
    for number,line in enumerate(data.splitlines(keepends=True),1):
        if line.strip():
            where=f'decisions.jsonl line {number}'
            try: event=json.loads(line.decode('utf-8'))
            except (UnicodeDecodeError,json.JSONDecodeError) as exc:
                if data[offset+len(line):].strip() or _contains_event(line):
                    raise ValueError(f'{where}: inspect damaged or joined records manually') from exc
                if recover: return events,(number,offset)
                raise ValueError(f'{where}: damaged tail. Preview with recover-log') from exc
            if not isinstance(event,dict) or not all(isinstance(event.get(k),str) for k in ('op','clip')):
                raise ValueError(f'{where}: inspect invalid event manually')
            events.append(event)
        offset+=len(line)
    return events,None

def history(root):
    if not root.exists(): return []
    with _journal(root) as (_,data,_):
        return _scan(data)[0]

def recover_journal(root,apply=False):
    """Only an explicit repair may isolate a damaged final line. Keep the original bytes."""
    with _journal(root,apply) as (path,data,fd):
        events,tail=_scan(data,recover=True)
        result=dict(status='clean',records=len(events))
        if not tail: return result
        number,offset=tail
        result.update(status='recoverable',line=number,tail_bytes=len(data)-offset)
        if not apply: return result
        with tempfile.TemporaryDirectory(dir=root,prefix='.repair-') as work:
            original=Path(work)/'original'
            prefix=Path(work)/'prefix'
            for dest,content,mode in ((original,data,0o600),(prefix,data[:offset],path.stat().st_mode&0o777)):
                with dest.open('xb') as f:
                    os.fchmod(f.fileno(),mode)
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
            tag=Path(work).name.removeprefix('.repair-')
            backup=path.with_name(f'{path.name}.{tag}.bak')
            os.link(original,backup)  # publish only a complete, unique backup
            os.fsync(fd)
            if path.is_symlink() or path.read_bytes()!=data:
                raise ValueError('decisions.jsonl changed during recovery. Inspect before retrying')
            prefix.replace(path)
            os.fsync(fd)
        return dict(result,status='recovered',backup=backup.name)

def selected(root):
    return {e['clip']:e for e in history(root) if e['op']=='select'}

def record(root,op,clip,note,*,guard=None,**fields):
    if not note.strip(): raise ValueError("Name the evidence or reason")
    with _journal(root,True) as (path,data,_):
        records=_scan(data)[0]
        if guard: guard({e['clip']:e for e in records if e['op']=='select'})
        event=dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(),op=op,clip=ident(clip),note=note,**fields)
        separator=b'\n' if data and not data.endswith(b'\n') else b''
        line=json.dumps(event,ensure_ascii=False).encode('utf-8')
        with path.open('ab') as f:
            f.write(separator+line+b'\n')
            f.flush()
            os.fsync(f.fileno())
    return event

def proposal(root,key,start=0,end=None,crop=None,omit=None,gain=0):
    folder,receipt=resolve(root,key)
    info=receipt['facts']
    # Container duration can include AAC padding beyond the last picture.
    limit=info.get('video_seconds')
    if limit is None:
        limit=float(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
            '-show_entries','stream=duration','-of','csv=p=0',str(folder/'native.mp4')]))
    end=limit if end is None else end
    if not 0<=start<end<=limit+.001: raise ValueError('Trim outside media')
    if round(start*24)>=round(end*24): raise ValueError("Trim shorter than one frame")
    if not math.isfinite(gain): raise ValueError('Expected a finite adjustment in dB')
    if omit and not round(start*24)<omit[0]<omit[1]<round(end*24):
        raise ValueError("An omitted interval must be strictly inside the retained range")
    if crop:
        # Frame bounds refer to the 24 fps source, before trimming.
        m,n,x,y,w,h=([0]+list(crop)) if len(crop)==5 else crop
        if not (0<=m<n and n>round(start*24) and m<round(end*24)
            and min(x,y)>=0 and min(w,h)>0 and x+w<=info['width'] and y+h<=info['height']
            and not any(z%2 for z in [x,y,w,h]) and w*info['height']==h*info['width']):
            raise ValueError('Crop needs an exclusive end frame and an even rectangle at the source aspect ratio')
    return dict(clip=folder.parent.name,take=folder.name,sha256=receipt['sha256'],
                  start=start,end=end,crop=crop,omit=omit,gain_db=gain,plan=fingerprint(load(folder/'binding.json')))

def select(root,key,note,start=0,end=None,crop=None,omit=None,gain=0):
    return record(root,'select',note=note,**proposal(root,key,start,end,crop,omit,gain))

def spans(edit):
    if edit.get('omit'):
        a,b=edit['omit']
        return [dict(edit,end=a/24),dict(edit,start=b/24)]
    return [edit]

def prepare_part(folder,e,w,h,part):
    f0,f1=round(e['start']*24),round(e['end']*24)
    frames=f1-f0
    if frames<1: raise ValueError("Trim shorter than one frame")
    scale=f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p"
    head=f"[0:v]fps=24,trim=start_frame={f0}:end_frame={f1},setpts=PTS-STARTPTS"
    if e.get('crop'):
        crop=e['crop']
        m,n,x,y,cw,ch=([0]+list(crop)) if len(crop)==5 else crop
        # Overlay the cropped setup on the original frame clock. No extra cuts or wall-time drift.
        a,b=max(m,f0)-f0,min(n,f1)-f0
        vf=(f"{head},split[a][b];[a]{scale}[original];"
            f"[b]crop={cw}:{ch}:{x}:{y},{scale}[detail];"
            f"[original][detail]overlay=enable='between(n,{a},{b-1})':shortest=1,format=yuv420p[out]")
    else: vf=f"{head},{scale}[out]"
    gain=float(e.get('gain_db',0))
    af=(f"aresample=48000,atrim=start_sample={f0*2000}:end_sample={f1*2000},asetpts=PTS-STARTPTS,volume={gain}dB,"
        f"apad,atrim=end_sample={frames*2000},afade=t=in:ns=384,afade=t=out:ss={frames*2000-576}:ns=576")
    run('-i',folder/'native.mp4','-filter_complex_threads','2','-filter_complex',vf,'-map','[out]','-map','0:a:0',
        '-af',af,'-ac','2','-c:v','libx264','-preset','veryfast','-crf','15','-threads','6','-video_track_timescale','24000',
        '-c:a','pcm_s16le',part)
    return frames

def compose(work,tracks,probe,size=None):
    """One frame and sound path for both reversible local previews and the export."""
    w,h=size or (tracks[0][2]['width'],tracks[0][2]['height'])
    timeline=[]
    total=0
    parts=[]
    for folder,e,meta in tracks:
        begin=total
        for span in spans(e):
            part=Path(work)/f'{len(parts):04}.mov'
            frames=prepare_part(folder,span,w,h,part)
            length=frames/24
            parts.append(f"file '{part.name}'\nduration {length:.8f}\n")
            total+=frames
        timeline.append(dict(e,from_frame=begin,to_frame_exclusive=total))
    manifest=Path(work)/'parts.txt'
    manifest.write_text(''.join(parts))
    tmp=Path(work)/'checking.mp4'
    run('-f','concat','-safe','1','-i',manifest,'-c:v','copy','-af','aresample=async=1:first_pts=0','-c:a','aac',
        '-b:a','192k','-movflags','+faststart',tmp)
    facts=probe(tmp)
    if facts['frames']!=total or abs(facts['duration']-total/24)>0.08: raise ValueError(f"Unexpected duration: {facts}")
    return tmp,timeline,facts


def export(root,film,out,partial,probe,through=None):
    out=ident(out)
    picks=selected(root)
    tracks=[]
    missing=[]
    ids=[c['id'] for c in film['clips']]
    stop=ids.index(through)+1 if through else len(ids)
    for clip in film['clips'][:stop]:
        key=clip['id']
        e=picks.get(key)
        if not e: missing.append(key); continue
        folder,info=resolve(root,key+'/'+e['take'],e)
        if info['sha256']!=e['sha256']: raise ValueError(f"Changed take {key}")
        if e['plan']!=fingerprint(compile_clip(film,clip)):
            print(f"NOTE {key}: current board differs from your selected take. Using the explicit selection.")
        tracks.append((folder,e,info['facts']))
    if missing and not partial: raise ValueError('Select remaining clips or use --partial: '+', '.join(missing))
    missing.extend(ids[stop:])
    if not tracks: raise ValueError('No selected takes')
    directory=root/'cuts'/out
    directory.parent.mkdir(exist_ok=True,parents=True)
    if directory.exists(): raise FileExistsError(f"Cut already exists: {directory.name}")
    with tempfile.TemporaryDirectory(dir=directory.parent,prefix=".editing-") as work:
        publish=Path(work)/"deliver"
        publish.mkdir()
        tmp,timeline,facts=compose(Path(work),tracks,probe)
        from timeline import stamp
        reel=dict(timeline=timeline,missing=missing,sha256=digest(tmp),facts=facts)
        write(publish/'edit.json',dict(reel,manifest_sha256=stamp(reel)))
        tmp.rename(publish/('preview.mp4' if missing else 'film.mp4'))
        try:
            run('-i',publish/('preview.mp4' if missing else 'film.mp4'),'-frames:v','1','-q:v','2',publish/'poster.jpg')
        except subprocess.CalledProcessError:
            print('Movie verified. Could not save a first-frame poster.')
        publish.rename(directory)
        print(directory, facts, 'not included',missing)
