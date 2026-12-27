"""Non-destructive finishing of a locked R³ cut. All edit decisions use master frame numbers."""
from bisect import bisect_left
import argparse
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile

from direct import ident
from worker import load, write, digest, fingerprint
from timeline import read_cut, parts, FPS
from audit import scan

RATE = 48000
SPF = RATE // FPS
DEFAULTS = load(Path(__file__).resolve().parents[1]/'assets/post.json')


def mix_profile(plan):
    return plan.get('profile',DEFAULTS)['mix']


def suggested_profile(plan):
    """Creative ranges remain editable. Flag unexamined defaults without blocking a rough pass."""
    notes=[]
    if not plan['rates'] and plan['speed']!=1:
        notes.append('Uniform tempo. Listen to the fastest exchange and the longest emotional pause.')
    if not plan['music']:
        notes.append('Check the native mix and confirm intentional absence of a separate score.')
    if not plan['omit']:
        notes.append('Check repeated holds. Leave meaningful pauses untouched.')
    return notes


def ff(*args):
    return subprocess.check_output(['ffmpeg','-nostdin','-v','error','-xerror',*map(str,args)])


def master(root, source):
    kind, name = source.split('/', 1)
    if root not in (root/kind/name).resolve().parents:
        raise ValueError('Expected a master in this project')
    ident(name)
    if kind == 'cuts':
        f, reel = read_cut(root,name)
        if reel['missing']:
            raise ValueError('Finish the cut or use the original preview')
    elif kind == 'editions':
        f = root/kind/name/'film.mp4'
        reel = load(f.with_name('conform.json'))
        if reel.pop('manifest') != fingerprint(reel) or digest(f)!=reel['sha256']:
            raise ValueError('Changed composite or conform record')
    else:
        raise ValueError('Expected cuts/NAME or editions/NAME')
    return f, reel


def merge(windows, gap=0):
    out=[]
    for a,b in sorted(windows):
        if b<=a:
            continue
        if out and a<=out[-1][1]+gap:
            out[-1][1]=max(out[-1][1],b)
        else:
            out.append([a,b])
    return out


def index(root,reel):
    # Translate each retained island separately, including retakes and internal omissions.
    spoken=[]; words=[]; chapters=[]; cuts=set(); uncertain=[]
    n=0
    for e in reel['timeline']:
        cid=ident(e['clip'])
        if n!=e['from_frame']:
            raise ValueError('Non-contiguous master')
        if chapters and chapters[-1]['clip']==cid:
            chapters[-1]['end']=e['to_frame_exclusive']
        else:
            chapters.append(dict(clip=cid,start=n,end=e['to_frame_exclusive']))
        folder=root/'takes'/cid/ident(e['take'])
        try:
            ev=load(folder/'evidence.json')
            if ev['video_sha256']!=e['sha256']:
                ev={}
        except (OSError,ValueError,KeyError):
            ev={}
        for left,right,a,b in parts(e):
            n=right
            cuts.add(left)
            def shift(t):
                return max(left,min(right,left+float(t)*FPS-a))
            for t in ev.get('possible_cuts') or []:
                cuts.add(round(shift(t)))
            for key,seq in [('vad',spoken),('words',words)]:
                for row in ev.get(key) or []:
                    pair=row.get('timestamp') if key=='words' else (row.get('start'),row.get('end'))
                    if pair and len(pair)==2 and all(type(v) in (int,float) and math.isfinite(v) for v in pair):
                        x,y=map(shift,pair)
                        if y>x:
                            seq.append([math.floor(x),math.ceil(y)])
            if not ev.get('vad') and (not ev or ev.get('planned_words')):
                uncertain.append([left,right])
        if n!=e['to_frame_exclusive']:
            raise ValueError('Incorrect master edit boundaries')
    if not n or n!=reel['facts']['frames']:
        raise ValueError('Frame count mismatch')
    return dict(frames=n,chapters=chapters,boundaries=sorted(cuts|{n}),
                voice=merge(spoken),words=merge(words),uncertain=merge(uncertain))


def suggestions(path,idx):
    """Rank low-motion shoulders of cuts. Never turn a detector result into an edit."""
    import numpy as np
    small=np.frombuffer(ff('-i',path,'-an','-vf','scale=64:36,format=gray','-f','rawvideo','-'),np.uint8).reshape(-1,2304)
    if len(small)!=idx['frames']:
        raise ValueError('Picture count differs from edit')
    movement=np.abs(np.diff(small.astype(np.int16),axis=0)).mean(axis=1)
    available=np.ones(len(small),dtype=bool)
    for a,b in idx['voice']+idx['words']+idx['uncertain']:
        available[max(0,a-5):b+5]=False
    # Word timestamps may span whole sentences, even where the mix is nearly silent.
    # Independent measurements can flag those shoulders for listening, never for auto-removal.
    track=pcm(path)
    count=min(len(track)//SPF,len(small))
    quiet=np.zeros(len(small),dtype=bool)
    power=np.mean(track[:count*SPF].reshape(count,-1)**2,axis=1)
    quiet[:count]=power < 10**(-49/10)
    candidates=[]
    for a,b in zip(idx['boundaries'],idx['boundaries'][1:]):
        if b-a<26: continue
        for edge in ['head','tail']:
            cap=min(36,b-a-16)
            def shoulder(mask):
                span=mask[a:b][:cap] if edge=='head' else mask[a:b][::-1][:cap]
                return int(np.cumprod(span).sum())
            safe=shoulder(available)
            k=max(safe,shoulder(quiet)-4)
            if k<8: continue
            x,y=(a,a+k) if edge=='head' else (b-k,b)
            score=round(float(movement[x:y-1].mean()),2)
            if score<5:
                candidates.append(dict(start=x,end=y,edge=edge,mean_motion=score,
                                       reason='low_mix_recheck_speech' if k>safe else 'speech_gap'))
    return sorted(candidates,key=lambda c:c['mean_motion'])


def freeze(root,source):
    path,reel=master(root,source)
    idx=index(root,reel)
    return path,idx,dict(source=source,sha256=reel['sha256'],timeline=fingerprint(reel['timeline']),
                         evidence=fingerprint(idx))


def interval(a,b,n):
    if type(a)!=int or type(b)!=int or not 0<=a<b<=n:
        raise ValueError(f'Invalid half-open master interval {a},{b}')
    return a,b


def compile_edits(idx,plan):
    n=idx['frames']
    gaps=[]; rates=[]; warnings=[]
    for row in plan['omit']:
        a,b=interval(row['start'],row['end'],n)
        if not row['why'].strip() or gaps and gaps[-1][1]>=a:
            raise ValueError('Use separate ordered trims with editorial reasons')
        if any(x<b and y>a for x,y in plan['protect']):
            raise ValueError(f'Trim touches protected action at {a}')
        if any(x<b+4 and y>a-4 for x,y in idx['voice']+idx['words']+idx['uncertain']+plan['extra_voice']):
            if not row.get('listened','').strip():
                raise ValueError(f'Replay original sound near {a} and document the actual boundary in listened')
            warnings.append(dict(recheck_cut=a,listen=row['listened']))
        gaps.append((a,b))
    for a,b in plan['protect']+plan['extra_voice']:
        interval(a,b,n)
    for a,b,speed in plan['rates']:
        interval(a,b,n)
        if isinstance(speed,str):
            speed=plan.get('profile',DEFAULTS)['tempo'].get(speed)
        if rates and a<rates[-1][1] or type(speed) not in (float,int) or not 1<=speed<=2:
            raise ValueError('Use ordered, non-overlapping 1–2x speed regions')
        rates.append((a,b,speed))
    if not 1<=plan['speed']<=2:
        raise ValueError('Expected a base speed from 1 to 2')
    edges=sorted({0,n}|{x for row in gaps+rates for x in row[:2]})
    kept=[]
    for a,b in zip(edges,edges[1:]):
        if any(x<=a<y for x,y in gaps): continue
        speed=next((s for x,y,s in rates if x<=a<y),plan['speed'])
        if kept and kept[-1][1:]==[a,speed]:
            kept[-1][1]=b
        else:
            kept.append([a,b,speed])
    spans=[]; cursor=0
    for a,b,s in kept:
        size=round((b-a)/s)
        if size<3:
            raise ValueError('Combine tiny retained sections before retiming')
        spans.append([a,b,cursor,cursor+size])
        cursor+=size
    if not spans: raise ValueError('Nothing retained')
    # A short protected beat can fall between samples even when no trim touched it.
    frames=retained(spans)
    for a,b in plan['protect']:
        if bisect_left(frames,a)==bisect_left(frames,b):
            raise ValueError(f'No frame retained for protected action at {a}. Use native speed around it.')
    for prev,current in zip(spans,spans[1:]):
        join=current[0]
        if prev[1]==join and any(a<join<b for a,b in idx['voice']+plan['extra_voice']):
            warnings.append(dict(listen_speed_change=join,output_frame=current[2]))
    for chap in chapter_map(idx,spans):
        if chap['end']<=chap['start']:
            raise ValueError('Use the editorial journal for removing entire story beats')
    return spans,warnings


def project(spans,t):
    for a,b,x,y in spans:
        if t<=a: return x
        if t<b: return x+(t-a)*(y-x)/(b-a)
    return spans[-1][3]


def voices(idx,plan,spans):
    windows=idx['voice']+idx['words']+idx['uncertain']+plan['extra_voice']
    return merge([(round(project(spans,a)*SPF),round(project(spans,b)*SPF)) for a,b in windows],int(mix_profile(plan)['merge_pause_s']*RATE))


def retained(spans):
    """Match select_filter exactly. For half ties retain the earlier frame."""
    return [a+((f-x)*(b-a-1)*2+y-x-2)//(2*(y-x-1))
            for a,b,x,y in spans for f in range(x,y)]


def chapter_map(idx,spans):
    frames=retained(spans)
    return [dict(clip=c['clip'],start=bisect_left(frames,c['start']),end=bisect_left(frames,c['end']))
            for c in idx['chapters']]


def select_filter(spans):
    # Uniform samples within each retained span, including its first and last frame.
    tests=[]
    for a,b,x,y in spans:
        ratio=f'*{y-x-1}/{b-a-1}'
        tests.append(f'between(n,{a},{b-1})*gt(floor((n-{a}+0.5){ratio}),floor((n-{a}-0.5){ratio}))')
    return "select='" + '+'.join(tests) + "',setpts=N/(24*TB)"


def pcm(path):
    import numpy as np
    return np.frombuffer(ff('-i',path,'-vn','-ac','2','-ar',RATE,'-f','f32le','-'),'<f4').reshape(-1,2)


def tempo(raw,spans):
    import numpy as np
    out=np.empty((spans[-1][3]*SPF,2),dtype='<f4')
    for a,b,x,y in spans:
        part=raw[a*SPF:b*SPF]
        needed=(y-x)*SPF
        if len(part)<(b-a)*SPF-1024:
            raise ValueError('Source audio ends early')
        if b-a!=y-x:
            # Pad out the last analysis window of WSOLA so the last consonant survives.
            args=['ffmpeg','-nostdin','-v','error','-f','f32le','-ar',str(RATE),'-ac','2','-i','-',
                  '-af',f'apad=pad_dur=0.12,atempo={(b-a)/(y-x):.10f}','-f','f32le','-']
            part=np.frombuffer(subprocess.check_output(args,input=part.tobytes()),'<f4').reshape(-1,2)
        dst=out[x*SPF:y*SPF]
        dst[:]=0
        dst[:len(part)]=part[:needed]
        if len(part)<needed-1024: raise ValueError('Tempo processor returned short sound')
        fade=np.linspace(0,1,192,dtype=np.float32)[:,None]
        dst[:192]*=fade
        dst[-192:]*=fade[::-1]
    return out


def envelope(start,n,speech,duck,fadein,fadeout,mix=None):
    import numpy as np
    mix=mix or DEFAULTS['mix']
    curve=np.ones(n,dtype=np.float32)
    # Piecewise ramps are placed on the full clock before intersecting a music cue.
    for a,b in speech:
        x,y=a-round(mix['attack_s']*RATE),b+round(mix['release_s']*RATE)
        lo,hi=max(start,x),min(start+n,y)
        if lo>=hi: continue
        floor=10**(-duck/20)
        sub=curve[lo-start:hi-start]
        np.minimum(sub,np.interp(np.arange(lo,hi),[x,a,b,y],[1,floor,floor,1]),out=sub)
    for v,t in [(curve,fadein),(curve[::-1],fadeout)]:
        k=min(n,round(t*RATE))
        v[:k]*=np.sin(np.linspace(0,math.pi/2,k))**2
    return curve


def levels(path):
    report=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-nostats','-i',str(path),'-vn',
        '-af','ebur128=peak=true:framelog=verbose','-f','null','-'],check=True,
        stderr=subprocess.PIPE,text=True).stderr
    def read(pattern):
        values=re.findall(pattern,report)
        if not values or not math.isfinite(float(values[-1])):
            raise ValueError('Empty or unreadable soundtrack')
        return float(values[-1])
    return dict(lufs=read(r'I:\s+([-0-9.]+) LUFS'),peak=read(r'Peak:\s+([-0-9.]+) dBFS'))


def score(root,plan,spans,speech,mix):
    import numpy as np
    cues=[]; tracks={}
    end=spans[-1][3]*SPF
    for row in plan['music']:
        f=(root/row['file']).resolve()
        if root not in f.parents or not f.is_file() or f.suffix.lower() not in ('.wav','.flac','.m4a','.mp3'):
            raise ValueError('Use a local score file in the project')
        if f not in tracks:
            tracks[f]=(digest(f),pcm(f))
        sha,data=tracks[f]
        if row.get('sha256',sha)!=sha: raise ValueError('Score changed')
        row['sha256']=sha
        offset=round(row.get('offset',0)*RATE)
        n=round(row['seconds']*RATE)
        t=row['at']
        if not (0<=t<=spans[-1][1] and type(t)==int and 0<=offset<offset+n<=len(data)):
            raise ValueError('Invalid music anchor or unavailable score region')
        start=round(project(spans,t)*SPF)-(n if row.get('end_at',False) else 0)
        if start<0 or start+n>end: raise ValueError('Cue exceeds picture duration')
        fadein,fadeout=row.get('fade',[.18,.7])
        duck=row.get('duck_db',mix_profile(plan)['duck_db'])
        target=row.get('rms_db',mix_profile(plan)['music_rms_db'])
        if not (0<fadein<=n/RATE and 0<fadeout<=n/RATE and 0<=duck<=32 and -60<=target<=-10):
            raise ValueError('Invalid music envelope')
        clip=data[offset:offset+n]
        rms=float(np.sqrt(np.mean(clip**2)))
        if not rms>1e-6: raise ValueError('Music cue has no sound')
        env=envelope(start,n,speech,duck,fadein,fadeout,mix_profile(plan))
        gain=10**(target/20)/rms
        mix[start:start+n]+=clip*(env*gain)[:,None]
        cues.append(dict(start=round(start/RATE,4),end=round((start+n)/RATE,4),duck_db=duck,
                         gain_db=round(20*math.log10(gain),2),sha256=sha))
    return cues


def render(root,plan,folder):
    path,idx,lock=freeze(root,plan['master']['source'])
    if lock!=plan['master']: raise ValueError('Master or evidence changed. Re-plan from the new edit.')
    spans,warnings=compile_edits(idx,plan)
    n=spans[-1][3]
    speech=voices(idx,plan,spans)
    audio=tempo(pcm(path),spans)
    cues=score(root,plan,spans,speech,audio)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        tmp=Path(work)
        mix=tmp/'mix.wav'
        subprocess.run(['ffmpeg','-v','error','-f','f32le','-ac','2','-ar',str(RATE),'-i','-',
                        '-c:a','pcm_f32le',str(mix)],input=audio.tobytes(),check=True)
        del audio
        raw=levels(mix)
        gain=mix_profile(plan)['target_lufs']-raw['lufs']
        # Compensate limiter latency. Keep headroom for AAC conversion, then meter the AAC itself.
        af=f'volume={gain}dB,alimiter=limit=0.78:attack=5:release=85:level=0:latency=1'
        bundle=tmp/'result'
        bundle.mkdir()
        dest=bundle/'film.mp4'
        ff('-i',path,'-i',mix,'-map','0:v:0','-map','1:a:0','-vf',select_filter(spans),'-af',af,
           '-map_metadata','-1','-map_chapters','-1','-c:v','libx264','-crf',16,'-preset','veryfast',
           '-pix_fmt','yuv420p','-r',FPS,'-c:a','aac','-ar',RATE,'-b:a','224k','-movflags','+faststart',dest)
        audit=scan(dest,n)
        final=levels(dest)
        for gap in audit['attention']: warnings.append(gap)
        if abs(final['lufs']-mix_profile(plan)['target_lufs'])>1 or final['peak']>mix_profile(plan)['peak_limit_dbtp']:
            warnings.append({'check_mix':final})
        if freeze(root,lock['source'])[2]!=lock: raise ValueError('Master changed during render')
        report=dict(sha256=digest(dest),plan=plan,review_notes=suggested_profile(plan),frames=n,seconds=n/FPS,spans=spans,cues=cues,
                    scan=audit,mix=final,attention=warnings,check_frames=[x for _,_,x,_ in spans[1:]],
                    removed_frames=idx['frames']-sum(b-a for a,b,_,_ in spans),
                    chapters=chapter_map(idx,spans))
        write(bundle/'report.json',dict(report,stamp=fingerprint(report)))
        bundle.rename(folder/'result')
        return {k:report[k] for k in ('frames','seconds','sha256','removed_frames','mix','attention')}


def verify(folder):
    d=load(folder/'result/report.json')
    if d.pop('stamp')!=fingerprint(d) or digest(folder/'result/film.mp4')!=d['sha256']:
        raise ValueError('Review the recorded export, not modified media')
    return d


def inspect(folder,data):
    # No model calls. This stays next to the frozen render and does not run movie-supplied script.
    events={}; deleted={}
    def tag(f,label):
        f=max(0,min(data['frames']-1,f))
        events.setdefault(f,[]).append(label)
    for a,b,x,y in data['spans']:
        if x>0:
            tag(x,'变速')
    for r in data['plan']['omit']:
        f=round(project(data['spans'],r['start']))
        deleted[max(0,min(f,data['frames']-1))]=[r['start'],r['end']]
        events.pop(f,None)
        tag(f,'剪点 · '+r['why'])
    for cue in data['cues']:
        for key,label in [('start','配乐进入'),('end','配乐退出')]:
            tag(round(cue[key]*FPS),label)
    for row in data['scan']['attention']:
        tag(row['start'],{'freeze':'静帧','black':'黑场','silence':'静音'}[row['kind']])
    source=data['plan']['master']['source']
    kind,name=source.split('/')
    if kind not in ['cuts','editions']: raise ValueError('Unexpected source')
    ident(name)
    markers=[[f,' / '.join(tags),deleted.get(f)] for f,tags in sorted(events.items())]
    root=folder.parent.parent
    original=master(root,source)[1]
    if (original['sha256']!=data['plan']['master']['sha256'] or
            fingerprint(original['timeline'])!=data['plan']['master']['timeline']):
        raise ValueError('Original changed')
    payload=dict(master='../../../'+source+'/film.mp4',markers=markers,spans=data['spans'],mix=data['mix'])
    text=Path(__file__).with_name('post.html').read_text(encoding='utf8')
    page=folder/'result/review.html'
    if page.is_symlink(): raise ValueError('Unexpected review link')
    page.write_text(text.replace('__DATA__',json.dumps(payload,ensure_ascii=True).replace('<',r'\u003c')),encoding='utf8')
    return dict(page=str(page),positions=len(markers),mix=data['mix'])


def main(root,*argv):
    parser=argparse.ArgumentParser(prog='film.py PROJECT post')
    sub=parser.add_subparsers(dest='action',required=True)
    op=sub.add_parser('plan')
    op.add_argument('source'); op.add_argument('name')
    op.add_argument('--speed',type=float,default=DEFAULTS['tempo']['dialogue'])
    op=sub.add_parser('deliver',help='export an accepted post master, optionally with a persistent wordmark')
    op.add_argument('name')
    op.add_argument('release')
    op.add_argument('--brand',action='store_true',help='R3 Film Harness in the upper right')
    op.add_argument('--font',help='optional font path for --brand')
    op=sub.add_parser('check',help='audit accepted film, original sources, edit clock and an optional release')
    op.add_argument('name')
    op.add_argument('--release')
    for action in ('render','inspect','review','next','trace'):
        op=sub.add_parser(action)
        op.add_argument('name')
        if action=='review':
            op.add_argument('decision',choices=['revise','compare','accept'])
            for k in ['picture','sound','pacing']: op.add_argument('--'+k,required=True)
        if action=='next': op.add_argument('new')
        if action=='trace': op.add_argument('frame',type=int)
    args=parser.parse_args(argv)
    folder=root/'post'/ident(args.name)
    if folder.is_symlink() or (folder/'result').is_symlink() or root not in folder.resolve().parents: raise ValueError('Expected a project post folder')
    if args.action=='plan':
        path,idx,lock=freeze(root,args.source)
        picks=suggestions(path,idx)
        plan=dict(master=lock,profile=DEFAULTS,speed=args.speed,rates=[],omit=[],protect=[],extra_voice=[],music=[])
        compile_edits(idx,plan)
        folder.mkdir(parents=True,exist_ok=False)
        write(folder/'guide.json',dict(idx,candidates=picks))
        write(folder/'plan.json',plan)
        result=dict(plan=str(folder/'plan.json'),suggestions=len(picks),frames=idx['frames'])
    elif args.action=='deliver':
        from delivery import release
        result=release(folder,args.release,args.brand,args.font)
    elif args.action=='check':
        from delivery import check
        result=check(root,folder,args.release)
    elif args.action=='render':
        if (folder/'result').exists(): raise ValueError('Use review and next to create a new version')
        plan=load(folder/'plan.json')
        if 'parent' in plan:
            parent=plan['parent']
            prior=root/'post'/ident(parent['name'])
            report=verify(prior)
            if (parent['review']!=fingerprint(load(prior/'review.json')) or report['sha256']!=parent['sha256']
                    or plan['master']!=report['plan']['master']):
                raise ValueError('Prior review or source changed. Begin a new plan.')
        result=render(root,plan,folder)
        result['review_notes']=suggested_profile(plan)
        result['next']='post inspect '+args.name
    else:
        data=verify(folder)
        if args.action=='inspect':
            result=inspect(folder,data)
        elif args.action=='trace':
            if not 0<=args.frame<data['frames']: raise ValueError('Frame outside film')
            from timeline import to_source
            f=retained(data['spans'])[args.frame]
            _,reel=master(root,data['plan']['master']['source'])
            if reel['sha256']!=data['plan']['master']['sha256'] or fingerprint(reel['timeline'])!=data['plan']['master']['timeline']:
                raise ValueError('Recorded master changed')
            e=next(e for e in reel['timeline'] if e['from_frame']<=f<e['to_frame_exclusive'])
            result=dict(master_frame=f,clip=e['clip'],take=e['take'],native_frame=to_source(e,f))
        elif args.action=='review':
            if any(not note.strip() for note in [args.picture,args.sound,args.pacing]):
                raise ValueError('Record evidence for all three checks')
            result=dict(sha256=data['sha256'],report=fingerprint(data),decision=args.decision,
                        picture=args.picture,sound=args.sound,pacing=args.pacing)
            with (folder/'review.json').open('x',encoding='utf-8') as file:
                json.dump(result,file,ensure_ascii=False,indent=2)
            if args.decision=='accept':
                from transfer import after_accept
                result['diagnostic_index']=after_accept(root,args.name)
        else:
            note=load(folder/'review.json')
            if note['sha256']!=data['sha256'] or note['report']!=fingerprint(data):
                raise ValueError('Review does not match the export')
            dest=root/'post'/ident(args.new)
            plan=data['plan']
            plan.setdefault('profile',DEFAULTS)
            plan['parent']=dict(name=args.name,sha256=data['sha256'],review=fingerprint(note))
            dest.mkdir(exist_ok=False)
            write(dest/'plan.json',plan)
            write(dest/'guide.json',load(folder/'guide.json'))
            result=dict(plan=str(dest/'plan.json'),previous_review=note)
    print(json.dumps(result,ensure_ascii=False))
