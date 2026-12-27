"""Make a distribution copy from a reviewed post master. Never rewrite a cut or its audio."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from direct import ident
from worker import load, write, digest, fingerprint

BRAND = 'R3 Film Harness'


def accepted(folder):
    from post import verify
    report=verify(folder)
    note=load(folder/'review.json')
    if (note['decision']!='accept' or note['sha256']!=report['sha256']
            or note['report']!=fingerprint(report)):
        raise ValueError('Choose the reviewed, accepted post version')
    return report,note


def audio_id(media):
    return subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(media),
            '-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','-'],text=True).strip()


def geometry(media):
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','v:0',
        '-show_entries','stream=width,height,avg_frame_rate,nb_frames','-of','json',str(media)]))
    return info['streams'][0]


def typeface(font):
    if font:
        f=Path(font).expanduser()
        if not f.is_file(): raise ValueError('Specify a readable font file')
        return f
    for f in ('/System/Library/Fonts/Supplemental/Arial Bold.ttf',
              '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
              '/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf'):
        if Path(f).is_file(): return Path(f)
    raise ValueError('Supply --font with the path to a local bold typeface')


def typography(width,height,font):
    """Rasterize fixed ASCII glyphs into a reusable FFmpeg RGBA subtitle stream."""
    import numpy as np
    try:
        from PIL import ImageFont
    except ImportError as e:
        raise ValueError('Branded delivery requires Pillow for local typesetting') from e
    path=typeface(font)
    size=max(9,round(width*.0168))
    face=ImageFont.truetype(str(path),size)
    glyphs=face.getmask(BRAND,mode='L')
    gw,gh=glyphs.size
    r=max(1,round(size*.055))
    pad=r*2+2
    w,h=[(n+pad*2+1)//2*2 for n in (gw,gh)]
    if w>width*.28 or h>height*.25: raise ValueError('Brand text too large for frame')
    main=np.zeros((h,w),dtype='float32')
    main[pad:pad+gh,pad:pad+gw]=np.asarray(glyphs).reshape(gh,gw)/255.
    # A narrow soft outline keeps the wordmark legible over sky as well as candlelight.
    outline=np.maximum.reduce([np.roll(main,(i,j),(0,1)) for i in range(-r,r+1) for j in range(-r,r+1)])
    shadow=.48*outline+.22*np.roll(outline,r,0)
    alpha=.86*main
    a=alpha+(1-alpha)*shadow
    rgba=np.zeros((h,w,4),dtype=np.uint8)
    for i,v in enumerate([255,251,243]):
        rgba[:,:,i]=np.rint((alpha*v+shadow*(1-alpha)*14)/np.maximum(a,1e-6))
    rgba[:,:,3]=np.rint(a*255)
    x=(width-w-round(width*.025))//2*2
    y=round(height*.03)//2*2
    return rgba.tobytes(),dict(text=BRAND,x=x,y=y,w=w,h=h,size_px=size,font_hash=digest(path))


def verify_mark(master,film,raw,mark,total):
    """Compare decoded corner luma to the expected text on each original background."""
    import numpy as np
    from contextlib import ExitStack
    pixels=mark['w']*mark['h']
    rgba=np.frombuffer(raw,'uint8').reshape(-1,4)
    ink=rgba[:,:3]@np.array([.299,.587,.114],dtype='float32')
    alpha=rgba[:,3].astype('float32')/255
    crop='crop={w}:{h}:{x}:{y},format=gray'.format(**mark)
    def decode(src):
        return subprocess.Popen(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(src),'-an','-vf',crop,
                                 '-fps_mode','passthrough','-f','rawvideo','-'],stdout=subprocess.PIPE)
    def finish(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()
    def batch(pipe):
        data=pipe.read(pixels*64)
        if len(data)%pixels:
            raise ValueError('Incomplete frame at brand position')
        return np.frombuffer(data,'uint8').reshape(-1,pixels).astype('float32')
    n=0
    with ExitStack() as stack:
        before=decode(master)
        stack.callback(finish,before)
        after=decode(film)
        stack.callback(finish,after)
        while True:
            a,b=batch(before.stdout),batch(after.stdout)
            if len(a)!=len(b): raise ValueError('Unequal frame counts')
            if not len(a): break
            expected=(ink-a)*alpha
            denom=(expected**2).sum(axis=1)
            response=((b-a)*expected).sum(axis=1)/np.maximum(denom,1)
            missing=np.flatnonzero(response<.65)
            if len(missing):
                raise ValueError(f'Verify wordmark at frame {n+int(missing[0])}')
            n+=len(a)
        if before.wait() or after.wait() or n!=total:
            raise ValueError('Incomplete wordmark verification')
    return n


def release(folder,name,brand=False,font=None):
    from post import ff,scan
    report,note=accepted(folder)
    master=folder/'result/film.mp4'
    info=geometry(master)
    parent=folder/'exports'
    output=parent/ident(name)
    if parent.is_symlink() or output.is_symlink() or output.exists():
        raise ValueError('Choose a fresh delivery ID under this edition')
    if font and not brand: raise ValueError('--font requires --brand')
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        work=Path(tmp)
        result=work/'release'
        result.mkdir()
        film=result/'film.mp4'
        mark=None
        if brand:
            raw,mark=typography(info['width'],info['height'],font)
            line=work/'line.rgba'
            line.write_bytes(raw)
            ff('-i',master,'-f','rawvideo','-pixel_format','rgba','-video_size',f"{mark['w']}x{mark['h']}",
               '-framerate',24,'-i',line,'-filter_complex',
               f"[0:v][1:v]overlay=x={mark['x']}:y={mark['y']}:eof_action=repeat:repeatlast=1[v]",
               '-map','[v]','-map','0:a:0','-map_metadata','-1','-map_chapters','-1',
               '-c:v','libx264','-pix_fmt','yuv420p','-crf',14,'-preset','fast',
               '-c:a','copy','-movflags','+faststart',film)
        else:
            shutil.copyfile(master,film)
        checks=scan(film,report['frames'])
        sound=audio_id(film)
        if sound!=audio_id(master) or geometry(film)!=info:
            raise ValueError('Delivery audio or frame geometry changed')
        checked=verify_mark(master,film,raw,mark,report['frames']) if mark else 0
        if accepted(folder)!=(report,note):
            raise ValueError('Review changed while exporting')
        rec=dict(sha256=digest(film),master=report['sha256'],review=fingerprint(note),
                 media=info,audio=sound,watermark=mark,mark_frames=checked,scan=checks)
        write(result/'receipt.json',rec)
        result.rename(output)
    return dict(film=str(output/'film.mp4'),sha256=rec['sha256'],audio_copied=True,**info)


def editions(root):
    """Discover signed-off post renders independently of the live single-take board."""
    if (root/'post').is_symlink():
        return
    for review in sorted((root/'post').glob('*/review.json')):
        folder=review.parent
        try:
            if (folder.is_symlink() or (folder/'result').is_symlink() or review.is_symlink()
                    or (folder/'result/film.mp4').is_symlink() or load(review)['decision']!='accept'):
                continue
            ident(folder.name)
            report,_=accepted(folder)
            source=report['plan']['master']['source']
            kind,name=source.split('/')
            if kind not in ('editions','cuts'): continue
            ident(name)
            chapters=[dict(id=ident(c['clip']),start=c['start']/24) for c in report['chapters']]
            entry=dict(name=folder.name,source=source,sha256=report['sha256'],
                       seconds=report['frames']/24,chapters=chapters)
        except (ValueError,KeyError,TypeError,OSError,AttributeError):
            continue
        yield entry


def request_audit(root,sources):
    """Compare request evidence with the board. Multiple takes may share the same lines.

    This only measures input coverage. It cannot certify a word in the edited soundtrack.
    """
    import re
    from collections import Counter
    from sources import verified_hash
    cache={}
    notes=[]
    total=0
    expected={}
    if (root/'film.json').is_file():
        for clip in load(root/'film.json')['clips']:
            expected[clip['id']]=Counter((j,line[0],line[1].strip())
                for j,shot in enumerate(clip['shots'],1) for line in shot.get('lines',[]))
    for cid,takes in sources.items():
        seen=Counter()
        for take in sorted(takes):
            native=root/'takes'/cid/take
            binding=load(native/'binding.json')
            request=load(native/'request.json')
            lines=binding['dialogue']
            seen |= Counter(map(tuple,lines))
            words=re.findall(r'<d>\[[^\]]+\] (.*?)</d>',request['prompt'])
            if words!=[line[2] for line in lines]:
                notes.append(dict(clip=cid,take=take,check='speech_tags'))
            slots=[('image',ident(key),None) for key in binding['images']]
            slots.extend(('audio',ident(alias),owner) for owner,alias in binding['voices'].items())
            inputs=request['conditions']
            if len(inputs)!=len(slots):
                notes.append(dict(clip=cid,take=take,check='slot_count'))
            for item,(kind,key,owner) in zip(inputs,slots):
                ok=False
                if kind=='audio':
                    files=[root/'voices'/key/'sample.wav']
                else:
                    files=(root/'images').glob(key+'-*/generated.png')
                for path in files:
                    if kind=='image' and path.parent.name.rsplit('-',1)[0]!=key: continue
                    try:
                        receipt=load(path.with_name('receipt.json'))
                        if (item['type']==kind and receipt['sha256']==item['sha256']
                                and (not owner or receipt.get('speaker')==owner)
                                and verified_hash(path,cache)==item['sha256']):
                            ok=True
                            break
                    except (OSError,ValueError,KeyError,TypeError):
                        continue
                if ok: total+=1
                else: notes.append(dict(clip=cid,take=take,check=kind,asset=key))
        if cid in expected and expected[cid]!=seen:
            notes.append(dict(clip=cid,check='compare_board_dialogue'))
    return dict(verified_slots=total,board_lines=sum(sum(v.values()) for v in expected.values()),
                board_order_matches=bool(expected) and list(sources)==list(expected),attention=notes)


def check(root,folder,release_id=None):
    """Read-only final audit. Never creates an approval or changes the edit."""
    from post import master,index,compile_edits,chapter_map,scan
    from review import resolve
    report,note=accepted(folder)
    plan=report['plan']
    lock=plan['master']
    _,reel=master(root,lock['source'])
    if reel['sha256']!=lock['sha256'] or fingerprint(reel['timeline'])!=lock['timeline']:
        raise ValueError('Recorded master changed')
    idx=index(root,reel)
    if fingerprint(idx)!=lock['evidence']:
        raise ValueError('Timing evidence changed since picture lock. Check the archived guide.')
    spans,_=compile_edits(idx,plan)
    if (spans!=report['spans'] or spans[-1][3]!=report['frames'] or
            chapter_map(idx,spans)!=report['chapters']):
        raise ValueError('Delivery differs from locked edit or chapter clock')
    sources={}
    for row in reel['timeline']:
        cid,take=row['clip'],row['take']
        _,r=resolve(root,cid+'/'+take,row)
        if 'sources' in reel and r['request_sha256']!=reel['sources'][cid][take]:
            raise ValueError('Changed native request for '+cid+'/'+take)
        sources.setdefault(cid,set()).add(take)
    for cue in plan['music']:
        p=(root/cue['file']).resolve()
        if root not in p.parents or digest(p)!=cue['sha256']:
            raise ValueError('Score changed')
    movie=folder/'result/film.mp4'
    result=dict(accepted=folder.name,source=lock['source'],sha256=report['sha256'],
                requests=request_audit(root,sources),
                clips=len(sources),takes=sum(map(len,sources.values())),
                composite=[k for k,v in sources.items() if len(v)>1],
                trims=len(plan['omit']),protected=len(plan['protect']),cues=len(plan['music']),
                scan=scan(movie,report['frames']),mix=report['mix'])
    if release_id:
        dest=folder/'exports'/ident(release_id)
        file=dest/'film.mp4'
        if (dest.is_symlink() or file.is_symlink() or (dest/'receipt.json').is_symlink()
                or (folder/'exports').is_symlink()):
            raise ValueError('Expected a local release')
        rec=load(dest/'receipt.json')
        if (rec['master']!=report['sha256'] or rec['review']!=fingerprint(note)
                or rec['sha256']!=digest(file) or geometry(file)!=rec['media'] or rec['media']!=geometry(movie)
                or rec['audio']!=audio_id(movie) or rec['audio']!=audio_id(file)
                or (rec['watermark'] and rec['mark_frames']!=report['frames'])
                or (not rec['watermark'] and rec['sha256']!=rec['master'])):
            raise ValueError('Release receipt, picture or sound differs from delivery')
        result['release']=dict(name=release_id,sha256=rec['sha256'],audio_copied=True,
                               recorded_mark_frames=rec['mark_frames'],scan=scan(file,report['frames']))
    return result
