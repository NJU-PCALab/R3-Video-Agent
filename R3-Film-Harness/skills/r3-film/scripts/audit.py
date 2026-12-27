"""Review an exported film against its edit journal and the requests actually rendered."""
from collections import Counter
from fractions import Fraction
from pathlib import Path
import json, math, re, subprocess, tempfile

from worker import load, digest
from cut import selected
from direct import compile_clip
from timeline import changes, read_cut, parts, ranges, to_source, to_cut, frame_at, crop_at, FPS, stamp
from prepare import delta, target, same_binding
from review import resolve, add_cached_words
from speech_edit import review_audio


def scan(path, total):
    """Decode both streams. Deliberate fades, holds and silence are valid creative choices."""
    metadata=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries',
        'stream=codec_type,duration,avg_frame_rate,start_time','-of','json',str(path)],timeout=45))
    streams={v['codec_type']:v for v in metadata['streams']}
    if not {'audio','video'}<=streams.keys() or Fraction(streams['video']['avg_frame_rate'])!=FPS:
        raise ValueError('Expected a 24 fps sound export')
    dur={k:float(streams[k]['duration']) for k in ('video','audio')}
    if (any(not math.isfinite(n) or abs(n-total/FPS)>.08 for n in dur.values()) or
            any(abs(float(streams[k].get('start_time',0)))>.08 for k in dur)):
        raise ValueError('Stream duration or origin differs from the delivery clock')
    # A fixed downsample makes this scan inexpensive on long films. Keep FFmpeg's original clock.
    result=subprocess.run(['ffmpeg','-nostdin','-v','info','-xerror','-nostats','-progress','pipe:1',
        '-i',str(path),'-map','0:v:0','-map','0:a:0',
        '-vf','scale=320:-2,blackdetect=d=0.25:pix_th=0.055,freezedetect=n=-55dB:d=0.75',
        '-af','silencedetect=noise=-55dB:d=0.8','-f','null','-'],
        capture_output=True, text=True,timeout=max(180,total/FPS*3),check=True)
    counts=re.findall(r'(?m)^frame=\s*(\d+)',result.stdout)
    if not counts or int(counts[-1])!=total:
        raise ValueError('Decoded frame count differs from the edit')
    found=[]
    for kind in ['black','freeze','silence']:
        start=None
        for field,value in re.findall(kind+r'_(start|end):\s*([\d.e+-]+)',result.stderr):
            n=max(0,min(total,round(float(value)*FPS)))
            if field=='start':
                start=n
            elif start is not None:
                if n>start: found.append(dict(kind=kind,start=start,end=n))
                start=None
        if start is not None and start<total:
            found.append(dict(kind=kind,start=start,end=total))
    return dict(decoded=total,duration_s=dur,attention=sorted(found,key=lambda r:r['start']))


def read_evidence(folder,receipt):
    try:
        evidence=load(folder/'evidence.json')
        if isinstance(evidence,dict) and evidence.get('video_sha256')==receipt['sha256']:
            return add_cached_words(folder,evidence)
    except (OSError,ValueError):
        pass
    return {}


def shots(prompt):
    result=[]
    for num,body in re.findall(r'(?m)^\[Shot (\d+)\]\s*(.+)$',prompt):
        m=re.match(r'At (\d+):(\d+(?:\.\d+)?),',body)
        if int(num)!=len(result)+1 or result and not m:
            return []
        seconds=60*int(m[1])+float(m[2]) if m else 0
        result.append(dict(n=int(num),at=round(FPS*seconds),direction=body))
    return result


def source_length(folder,meta):
    # Older receipts only reported container duration. AAC padding is not a picture.
    if meta.get('frames'):
        return meta['frames']
    if meta.get('video_seconds'):
        return round(FPS*meta['video_seconds'])
    command=['ffprobe','-v','error','-select_streams','v:0','-show_entries',
             'stream=nb_frames,duration,avg_frame_rate','-of','json',str(folder/'native.mp4')]
    actual=json.loads(subprocess.check_output(command,timeout=30))['streams'][0]
    if Fraction(actual['avg_frame_rate'])!=FPS: raise ValueError('Unsupported source clock')
    return int(actual['nb_frames']) if actual.get('nb_frames','').isdigit() else round(FPS*float(actual['duration']))


def source_data(root,e,clip,film,cache):
    key=e['clip']+'/'+e['take']
    folder,receipt=resolve(root,key,e)
    if receipt['sha256']!=e['sha256']:
        raise ValueError('Edited take and receipt differ')
    request=load(folder/'request.json')
    binding=load(folder/'binding.json')
    if binding['id']!=e['clip'] or request.get('seed')!=binding.get('seed'):
        raise ValueError('Original binding does not identify this request')
    if (not isinstance(binding['dialogue'],list)
            or not all(isinstance(line,list) and len(line)==3 and type(line[0]) is int
                       and all(isinstance(s,str) for s in line[1:]) for line in binding['dialogue'])
            or not isinstance(binding['images'],list) or not isinstance(binding['voices'],dict)
            or not all(isinstance(k,str) for k in [*binding['images'],*binding['voices'],*binding['voices'].values()])):
        raise ValueError('Unreadable asset or dialogue binding')
    meta=receipt['facts']
    total=source_length(folder,meta)
    if type(total) is not int or total<=0 or Fraction(meta.get('fps','24/1'))!=FPS or ranges(e)[-1][1]>total:
        raise ValueError('Native clock and picture ranges differ')
    obs=read_evidence(folder,receipt)
    cuts=obs.get('possible_cuts')
    if (not isinstance(cuts,list) or not all(type(t) in (int,float) and 0<t<total/FPS for t in cuts)):
        cuts=None
    else:
        cuts=sorted(set(round(t*FPS) for t in cuts))
    markers=[]
    for n in cuts or []:
        t=to_cut(e,n)
        if t is not None and to_cut(e,n-1)==t-1:
            markers.append(t)
    audio=review_audio(obs,ranges(e),total)
    voice_windows=None
    if audio['vad']=='measured': voice_windows=[[v['start'],v['end']] for v in obs['vad']]
    # Never attribute a full unedited transcript or predicted speaker to the edited sound.
    diff=['not_on_current_board']
    if clip is not None:
        try:
            plan=compile_clip(film,clip)
            diff=delta(folder,target(root,film,plan,cache))
            if not diff and not same_binding(binding,plan):
                diff=['binding']
        except (ValueError,TypeError,KeyError,AttributeError,IndexError):
            diff=['board_unavailable']
    return dict(request=receipt['request_sha256'],prompt=request['prompt'],shots=shots(request['prompt']),
                planned=binding.get('dialogue',[]),images=binding['images'],voices=binding['voices'],
                source_frames=total,audio=audio,voice_windows=voice_windows,possible_cuts=cuts,cut_frames=markers,
                changed_inputs=diff,media='../../takes/'+key+'/native.mp4')


def row(root,e,film,clips,cache):
    result=dict(id=e['clip'],take=e['take'],spans=list(parts(e)),crop=e.get('crop'),gain=e.get('gain_db',0),
                start=e['from_frame'],end=e['to_frame_exclusive'])
    try:
        result.update(source_data(root,e,clips.get(e['clip']),film,cache))
    except (ValueError,KeyError,OSError,IndexError,TypeError,AttributeError,ArithmeticError,subprocess.SubprocessError):
        result['error']='unverified_source'
    return result


def at_frame(e,r,n,full=False):
    source=to_source(e,n)
    if source is None: raise ValueError('Time outside the edit')
    out=dict(id=r['id'],take=r['take'],frame=n,native_frame=source,native_seconds=round(source/FPS,6),
             crop=crop_at(e,source),gain_db=r['gain'])
    if r.get('error'):
        return dict(out,error=r['error'])
    visible=[shot for shot in r['shots'] if shot['at']<=source]
    out.update(request=r['request'],changed_inputs=r['changed_inputs'],images=r['images'],voices=r['voices'])
    if visible:
        shot=visible[-1]
        out.update(planned_shot=shot['n'],direction=shot['direction'],
                   planned_lines=[line[1:] for line in r['planned'] if line[0]==shot['n']])
    if r['possible_cuts'] is not None:
        out['native_scene_candidates']=r['possible_cuts']
    for i,(left,right,a,b) in enumerate(r['spans']):
        if left<=n<right:
            out['span']=[left,right,a,b]
            if i and n-left<FPS:
                out['resume_after_skip']=[r['spans'][i-1][3],a]
    # Nearby native flags are different from general warnings about a cut elsewhere.
    nearby=[e for e in r['audio']['events'] if abs(e['at_frame']-source)<=FPS/2]
    if nearby: out['nearby_native_cues']=nearby
    if r['planned'] and not out.get('planned_lines'):
        out['clip_dialogue']=r['planned']
    if r.get('voice_windows') is not None:
        out['native_vad_here']=any(a< (source+1)/FPS and source/FPS<b for a,b in r['voice_windows'])
    if full:
        out['prompt']=r['prompt']
    return out


def focus(root,film,file,reel,clock,full=False,memo=None):
    n=frame_at(clock)
    e=next((e for e in reel['timeline'] if e['from_frame']<=n<e['to_frame_exclusive']),None)
    if e is None:
        raise ValueError('Use a time before the exclusive end of the film')
    if memo is None: memo={}
    if e['clip'] not in memo:
        memo[e['clip']]=row(root,e,film,{c['id']:c for c in film['clips']},{})
    data=memo[e['clip']]
    return dict(cut=file.parent.name,**at_frame(e,data,n,full))


def watchlist(rows, attention, limit=4):
    """Give a human a short first pass. Preserve every detector cue separately."""
    cues=[]
    for row in rows:
        for left,_,_,_ in row['spans'][1:]:
            cues.append((2,0,left,'rejoin'))
        for e in row.get('audio',{}).get('events',[]):
            # A word estimate often includes the whole leading silence.
            if e['kind']!='speech_cut' and not (e['kind']=='word_cut' and e.get('voice_at_cut') is True):
                continue
            src=e['at_frame']
            for left,right,a,b in row['spans']:
                if src==a or src==b:
                    # Play across the join. At end of file use the last visible picture.
                    cues.append((0,0,min(rows[-1]['end']-1,left if src==a else right),'voice_edge'))
    for cue in attention:
        a,b=cue['start'],cue['end']
        kind=cue['kind']
        n=(a+b)//2
        if kind=='silence':
            # Compare only retained speech activity with the final mix, never a script.
            for row in rows:
                if row['end']<=a or row['start']>=b: continue
                for left,right,src,_ in row['spans']:
                    for start,end in row.get('voice_windows') or []:
                        x=max(a,left,left+start*FPS-src)
                        y=min(b,right,left+end*FPS-src)
                        if y-x>=FPS*.20:
                            n=int((x+y)/2)
                            kind='quiet_over_voice'
                            break
                    if kind=='quiet_over_voice': break
                if kind=='quiet_over_voice': break
        rank={'quiet_over_voice':0,'black':1,'freeze':3,'silence':4}[kind]
        cues.append((rank,a-b,n,kind))
    first=[]
    for _,_,n,why in sorted(cues):
        if any(abs(x['frame']-n)<2*FPS for x in first): continue
        first.append(dict(frame=n,why=why))
        if len(first)==limit: break
    return first


def overview(root,film,name,decode=False):
    file,reel=read_cut(root,name)
    clips={c['id']:c for c in film['clips']}
    cache={}
    rows=[row(root,e,film,clips,cache) for e in reel['timeline']]
    diff=changes(reel,film,selected(root))
    details=dict(title=film.get('title',''),name=name,source=file.name,media_sha256=reel['sha256'],
                 stamp=stamp(reel),clock=FPS,frames=reel['facts']['frames'],partial=bool(reel['missing']),
                 missing=reel['missing'],difference=diff,clips=rows)
    if decode:
        details['scan']=scan(file,details['frames'])
        details['review_first']=watchlist(rows,details['scan']['attention'])
        if digest(file)!=reel['sha256']:
            raise ValueError('Export changed during scan')
    return details


def summary(data):
    clips=data['clips']
    invalid=[c['id'] for c in clips if c.get('error')]
    result=dict(cut=data['name'],frames=data['frames'],clips=len(clips),partial=data['partial'],
                damaged_or_missing_sources=invalid,
                input_review=[c['id'] for c in clips if c.get('changed_inputs')],
                interior_joins=[c['spans'][1][0] for c in clips if len(c['spans'])>1])
    if data['difference']:
        result['edit_delta']={key:(val[:8] if isinstance(val,list) else val) for key,val in data['difference'].items()}
        if any(isinstance(a,list) and len(a)>8 for a in data['difference'].values()):
            result['delta_truncated']=True
    result['audio_cues']=dict(Counter(k for c in clips for k in c.get('audio',{}).get('flags',[])))
    result['decode']='not_run'
    if 'scan' in data:
        result['decode']='ok'
        result['scan_cues']=len(data['scan']['attention'])
        result['review_first']=data['review_first']
    result['scene_cues']=dict(native=sum(len(c.get('possible_cuts') or []) for c in clips),
                              retained=sum(len(c.get('cut_frames',[])) for c in clips),
                              unknown=sum(c.get('possible_cuts') is None for c in clips))
    result['current_selection']=not data['partial'] and not data['difference']
    result['needs_reconciliation']=bool(not result['current_selection'] or invalid or result['input_review'])
    return result


def search(data,text,offset=0,limit=8):
    # Match only exact IDs and original planned dialogue. Do not infer what survived.
    def plain(s): return ''.join(c for c in s.casefold() if c.isalnum())
    q=plain(text)
    if not q: raise ValueError('Use a line, speaker, clip, voice or reference ID')
    matches=[]
    for r in data['clips']:
        media=[r['id'],r['take']]+r.get('images',[])+list(r.get('voices',{}).values())
        ids=[key for key in media if key.casefold()==text.strip().casefold()]
        lines=[[n,who,line] for n,who,line in r.get('planned',[]) if q in plain(line) or text.strip().casefold()==who.casefold()]
        if ids or lines:
            matches.append(dict(clip=r['id'],from_frame=r['start'],until_frame=r['end'],ids=ids,planned_lines=lines))
    return dict(matches=matches[offset:offset+limit],more=max(0,len(matches)-offset-limit),
                sources_unavailable=[r['id'] for r in data['clips'] if r.get('error')])


def desk(root,details):
    folder=root/'cuts'/details['name']
    payload=(json.dumps(details,ensure_ascii=False,separators=(',',':'))
             .replace('&','\\u0026').replace('<','\\u003c').replace('>','\\u003e'))
    body=Path(__file__).with_name('audit.html').read_text(encoding='utf-8').replace('/*REEL*/',payload)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path=Path(tmp)/'index.html'
        path.write_text(body,encoding='utf-8')
        path.replace(folder/'audit.html')
    return 'cuts/'+details['name']+'/audit.html'


def run(root,film,args):
    if args.offset is not None and (args.find is None or args.offset<0):
        raise ValueError('Use a nonnegative --offset with --find')
    failed=False
    if args.blind is not None and (not args.at or args.prompt or args.desk or args.scan):
        raise ValueError('Use --blind SECONDS with --at only')
    if args.find is not None:
        if args.prompt or args.scan or args.desk: raise ValueError('Use --find on its own')
        data=overview(root,film,args.name)
        results={q:search(data,q,args.offset or 0) for q in args.find}
        result=results[args.find[0]] if len(results)==1 else results
    elif args.at is not None:
        file,reel=read_cut(root,args.name)
        memo={}
        if args.blind is not None:
            from blind import window
            results=[window(root,file,reel,q,args.blind) for q in args.at]
        else: results=[focus(root,film,file,reel,q,args.prompt,memo) for q in args.at]
        failed=any(r.get('error') for r in results)
        result=results[0] if len(results)==1 else results
        if args.scan or args.desk: raise ValueError('Run --scan or --desk on the full cut without --at')
    else:
        if args.prompt: raise ValueError('Use --prompt with --at TIME for the relevant request')
        details=overview(root,film,args.name,args.scan)
        result=summary(details)
        if args.desk: result['desk']=desk(root,details)
    print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    if failed or (args.find is None and args.at is None and result.get('damaged_or_missing_sources')):
        return 2
    return 0
