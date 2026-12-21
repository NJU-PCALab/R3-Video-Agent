"""Reversible pacing pass on actual media. Never overwrite the approved delivery."""
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
from .storage import sha,write
from .cut_room import _speech_locks
from .coverage_fix import target

def run(bin_dir,name,args):
    try:return subprocess.run([str(Path(bin_dir)/name),*map(str,args)],check=True,timeout=300,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout
    except subprocess.CalledProcessError as exc:
        raise ValueError(exc.stderr.decode(errors='replace')[-400:]) from exc

def freeze(row):
    r=row['receipt'];clip=row['clip'];obs=r.get('native_blind_speech') or {}
    if r.get('protected_endpoint') or r.get('protected_first_endpoint') or clip.get('camera_contract'):
        return 'protected_endpoint'
    if target(clip) or clip.get('camera_segments') or not clip.get('dialogue'):
        return 'action_or_cut'
    if obs.get('status')!='completed' or obs.get('source_audio_sha256')!=r.get('source_sha256') or not obs.get('vad') or not obs.get('words') or obs.get('vad_unit')!='seconds_from_sample_indices':
        return 'unknown_speech'
    if re.search(r'\b(?:pause|hold for|hold the gaze|hesitat\w*|lingers?|silent beat|tear\w*|sobs?)\b|哽咽|停顿|沉默|犹豫',
                 str([clip.get('director_beats'),clip.get('dialogue')]),re.I):
        return 'performance'
    return None

def trims(row,bin_dir,is_first,is_last):
    r=row['receipt'];n=r['frames'];reason=freeze(row)
    if reason:return 0,0,reason
    if not isinstance(obs:=r.get('native_blind_speech'),dict) or not isinstance(obs.get('words'),list):
        return 0,0,'unverified_words'
    protected=_speech_locks(row,n)
    if not protected:return 0,0,'unknown_speech'
    room=[min(30,min(a for a,b in protected)-16) if not is_first else 0,
          min(30,n-max(b for a,b in protected)-20) if not is_last else 0]
    if max(room)<6:return 0,0,'speech_margin'
    # Actual local changes and PCM transients veto a cut. No interior cuts or retiming.
    raw=run(bin_dir,'ffmpeg',['-v','error','-threads','1','-i',r['path'],'-an','-vf','scale=64:36,format=gray','-vsync','0','-f','rawvideo','-'])
    pcm=run(bin_dir,'ffmpeg',['-v','error','-threads','1','-i',r['audio_path'],'-ac','1','-ar','24000','-f','s16le','-'])
    pixels=64*36
    if len(raw)!=n*pixels or len(pcm)<2000*(n-1):return 0,0,'length_mismatch'
    def scan(side):
        count=0
        for k in range(max(0,min(room[side],n-3))):
            i=k if not side else n-1-k
            j=i+1 if not side else i-1
            a=raw[i*pixels:(i+1)*pixels];b=raw[j*pixels:(j+1)*pixels]
            diff=[abs(x-y) for x,y in zip(a,b)]
            if sum(diff)>pixels*3.5 or sum(x>24 for x in diff)>pixels*.026:break
            samples=memoryview(pcm[i*2000:(i+1)*2000]).cast('h')
            if not samples or max(map(abs,samples))>4300 or sum(x*x for x in samples)>len(samples)*520**2:break
            count+=1
        return count if count>=6 else 0
    return scan(0),scan(1),'observed_low_motion_quiet'

def render(bin_dir,rows,folder):
    base=Path(folder);base.mkdir(exist_ok=True,parents=True)
    frames=sum(e['end']-e['start'] for e in rows)
    with tempfile.TemporaryDirectory(dir=base) as d:
        tmp=Path(d);video=tmp/'preview.mp4';listing=tmp/'pieces.txt'
        listing.write_text(''.join(f"file '{i}.mkv'\n" for i in range(len(rows))))
        for i,e in enumerate(rows):
            a,b=e['start'],e['end']
            offset=e.get('video_start',a)
            vf=f"trim=start_frame={offset}:end_frame={offset+b-a},setpts=N/(24*TB)"
            af=f"aresample=48000,atrim=start_sample={a*2000}:end_sample={b*2000},asetpts=N/SR/TB,apad=whole_len={(b-a)*2000}"
            run(bin_dir,'ffmpeg',['-v','error','-threads','1','-i',e['video'],'-i',e['audio'],'-map','0:v:0','-map','1:a:0',
                '-vf',vf,'-af',af,'-c:v','libx264','-crf','0','-preset','ultrafast','-threads','2','-bf','0','-r','24',
                '-pix_fmt','yuv420p','-c:a','pcm_s16le','-ac','2',tmp/f'{i}.mkv'])
        run(bin_dir,'ffmpeg',['-v','error','-f','concat','-safe','1','-i',listing,'-map','0:v:0','-map','0:a:0',
            '-vf','settb=1/24000,setpts=N*1000','-r','24','-c:v','libx264','-preset','veryfast','-threads','3','-crf','17','-video_track_timescale','24000',
            '-af','asetpts=N/SR/TB','-c:a','aac','-b:a','192k','-movflags','+faststart',video])
        info=json.loads(run(bin_dir,'ffprobe',['-v','error','-show_streams','-of','json',video]))
        v,a=info['streams']
        if (v['r_frame_rate']!='24/1' or int(v['nb_frames'])!=frames or v['codec_type']!='video' or a['codec_type']!='audio'
            or abs(float(v['duration'])-frames/24)>.01 or abs(float(a['duration'])-frames/24)>.025
            or max(abs(float(q['start_time'])) for q in (v,a))>.001):
            raise ValueError('Preview verification failed')
        run(bin_dir,'ffmpeg',['-v','error','-xerror','-threads','2','-i',video,'-map','0:v','-map','0:a','-f','null','-'])
        digest=sha(video);path=base/('preview-'+digest[:16]+'.mp4');video.replace(path)
    return dict(path=str(path),sha256=digest,frames=frames,seconds=frames/24)

def preview(config,selected,folder):
    from .binding_contract import digest
    bin_dir=config['media_bin'];folder=Path(folder);edl=[]
    total=sum(row['receipt']['frames'] for row in selected)
    budget=max(0,total-math.ceil((config.get('task_contract') or {}).get('min_seconds',0)*24))
    for i,row in enumerate(selected):
        r=row['receipt']
        if r['fps']!=24 or sha(r['path'])!=r['sha256'] or sha(r['audio_path'])!=r['audio_sha256']:
            raise ValueError('Invalid frame rate or changed source')
        a,b,reason=trims(row,bin_dir,i==0,i==len(selected)-1)
        if a+b>=r['frames']-24:a=b=0
        a=min(a,budget);b=min(b,budget-a);budget-=a+b
        edl.append(dict(id=row['clip']['id'],video=r['path'],audio=r['audio_path'],video_sha256=r['sha256'],
                        audio_sha256=r['audio_sha256'],frames=r['frames'],start=a,end=r['frames']-b,reason=reason))
    folder.mkdir(parents=True,exist_ok=True)
    manifest=folder/('edit-'+digest(edl)[:16]+'.json')
    if manifest.exists():
        cached=json.loads(manifest.read_text())
        if cached.get('edl')==edl and cached.get('preview') and Path(cached['preview']['path']).is_file() and sha(cached['preview']['path'])==cached['preview']['sha256']:return cached
    changed=sum(e['start']+e['frames']-e['end'] for e in edl)
    meta=dict(edl=edl,manifest=str(manifest),original_frames=total,removed_frames=changed,master_unchanged=True,
              status='preview_only' if changed else 'keep_original',review_required=True)
    if changed:meta['preview']=render(bin_dir,edl,folder)
    write(manifest,meta)
    return meta

def insert_preview(config,parent,pickup,first,last,offset,folder):
    """Picture-only proof edit. Never replace native dialogue or change the timeline."""
    r=parent['receipt'];q=pickup['receipt'];n=r['frames']
    if (parent['clip']['id']!=pickup['clip_id'] or r['sha256']!=pickup['parent_sha256']
        or not pickup['quality']['ok'] or r.get('protected_endpoint') or r.get('protected_first_endpoint')
        or r['fps']!=24 or q['fps']!=24 or (r['width'],r['height'])!=(q['width'],q['height'])
        or sha(q['path'])!=q['sha256'] or sha(r['path'])!=r['sha256'] or sha(r['audio_path'])!=r['audio_sha256']):
        raise ValueError('Unverified source, action review, endpoint or geometry')
    if not (all(type(x) is int for x in (first,last,offset)) and 0<first<last<n and 0<=offset<=q['frames']-(last-first)):
        raise ValueError('Invalid frame boundaries')
    if any(first<b+4 and last>a-4 for a,b in _speech_locks(parent,n)):
        raise ValueError('Insert overlaps protected native speech')
    edl=[dict(video=p,audio=r['audio_path'],start=a,end=b,video_start=i)
         for p,a,b,i in [(r['path'],0,first,0),(q['path'],first,last,offset),(r['path'],last,n,last)]]
    result=dict(preview=render(config['media_bin'],edl,folder),edl=edl,master_unchanged=True,
                review_required=True,parent_sha256=r['sha256'],insert_sha256=q['sha256'],audio_sha256=r['audio_sha256'])
    write(Path(folder)/('insert-'+result['preview']['sha256'][:16]+'.json'),result)
    return result
