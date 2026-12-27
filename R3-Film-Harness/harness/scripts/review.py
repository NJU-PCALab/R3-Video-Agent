"""Gather evidence from native media. No model quality verdicts are inferred."""
import json, math, os, re, subprocess, tempfile
from pathlib import Path
from direct import ident
from worker import load,write,digest,fingerprint

# audio_sha256 identifies the ASR input. A fresh listen.wav from the same video
# can differ across FFmpeg versions, so track its digest independently.
_SPEECH_FIELDS = ('text', 'vad', 'words', 'audio_sha256', 'timestamp_credit')

def run(*args):
    return subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-y',*map(str,args)],check=True,timeout=600)

def resolve(root,key,selection=None):
    clip,sep,take=key.partition('/')
    parent=root/'takes'/ident(clip)
    matches=[parent/ident(take)] if sep else sorted(parent.glob('*/receipt.json'))
    if not sep: matches=[x.parent for x in matches]
    if len(matches)!=1: raise ValueError(f"Use clip/take for {key} ({len(matches)} completed takes)")
    dest=matches[0]
    info=load(dest/'receipt.json')
    req=load(dest/'request.json')
    binding=load(dest/'binding.json')
    if digest(dest/'native.mp4')!=info['sha256'] or fingerprint(req)!=info['request_sha256']:
        raise ValueError("Changed media or request")
    if not isinstance(binding,dict) or binding.get('prompt')!=req['prompt']:
        raise ValueError('Binding mismatch')
    signature=fingerprint(binding)
    if 'binding_sha256' in info and info['binding_sha256']!=signature:
        raise ValueError('Original binding changed')
    if selection is not None and ((selection['clip'],selection['take'],selection['sha256'])!=
            (clip,dest.name,info['sha256']) or selection.get('plan',signature)!=signature):
        raise ValueError('Selection no longer matches the original binding or take')
    return dest,info

def add_cached_words(folder, old, fresh_sha=None):
    """Use saved estimates only on the same sound. Caller has checked the video digest."""
    cache=folder/'asr.json'
    if 'words' in old or not isinstance(old.get('text'),str) or not old.get('text') or not cache.is_file():
        return old
    try:
        saved=load(cache)
        if (not isinstance(saved,dict) or not isinstance(saved.get('words'),list)
                or not saved['words'] or not saved.get('audio_sha256')
                or not all(saved.get(k)==old.get(k) for k in ('text','vad'))):
            return old
        signature=saved['audio_sha256']
        if old.get('audio_sha256',signature)!=signature:
            return old
        if fresh_sha is None:
            # A legacy WAV on disk can belong to a different inspection. Decode
            # the verified take into scratch space unless the evidence pins it.
            fresh_sha=old.get('listen_sha256')
            if fresh_sha is None:
                with tempfile.TemporaryDirectory() as tmp:
                    wav=Path(tmp)/'check.wav'
                    run('-i',folder/'native.mp4','-ac','1','-ar','16000','-vn',wav)
                    fresh_sha=digest(wav)
        if fresh_sha==signature:
            return {**old,**{k:saved[k] for k in _SPEECH_FIELDS if k in saved}}
    except (OSError,ValueError,subprocess.SubprocessError):
        pass  # Optional timings never invalidate playable media.
    return old


def evidence(root,key,speech=None):
    # Serialize an explicit re-inspection and detached screening of the same take.
    import fcntl
    folder,_=resolve(root,key)
    with (folder/'evidence.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _inspect(root,key,speech)


def _inspect(root,key,speech):
    folder,info=resolve(root,key)
    media=folder/'native.mp4'
    seconds=info['facts']['duration']
    count=max(4,math.ceil(seconds*1.8))
    cols=4
    # Use uniform sampling plus reported cut positions. These cannot prove lip sync.
    run('-i',media,'-vf',f'fps={count/seconds:.5f},scale=304:-2,tile={cols}x{math.ceil(count/cols)}:padding=2','-frames:v','1','-q:v','3',folder/'frames.jpg')
    analysis=subprocess.run(['ffmpeg','-v','info','-i',str(media),'-an','-vf',"scale=320:-2,select='gt(scene,0.26)',showinfo",'-f','null','-'],capture_output=True,text=True,check=True,timeout=180)
    cuts=[float(t) for t in re.findall(r'pts_time:([\d.]+)',analysis.stderr)]
    wav=folder/'listen.wav'
    run('-i',media,'-ac','1','-ar','16000','-vn',wav)
    result=dict(video_sha256=info['sha256'],listen_sha256=digest(wav),possible_cuts=cuts,frame_interval=seconds/count,
                planned_words=load(folder/'binding.json')['dialogue'])
    path=folder/'evidence.json'
    if path.exists():
        try: old=load(path)
        except ValueError: old={}
        if isinstance(old, dict) and old.get('video_sha256')==info['sha256']:
            if not speech:
                old=add_cached_words(folder,old,result['listen_sha256'])
            result.update({k:old[k] for k in (*_SPEECH_FIELDS, 'asr_note') if k in old})
    # Keep cuts and frames even if optional ASR fails. Never erase old speech on inspect.
    write(path,result)
    if speech:
        req=dict(audio_path=str(wav),audio_sha256=result['listen_sha256'],model_path=speech['asr_model_path'],language=speech.get('language','chinese'))
        write(folder/'asr-in.json',req)
        out=folder/'asr.json'
        saved=load(out) if out.exists() else {}
        if any(saved.get(k)!=req[k] for k in ('audio_sha256','model_path','language')):
            with (folder/'listen.log').open('ab') as log:
                subprocess.run([speech['asr_python'],'-B',speech['worker'],'--request',str(folder/'asr-in.json'),
                                '--response',str(out)],stdout=log,stderr=log,check=True,timeout=600,env=dict(os.environ,CUDA_VISIBLE_DEVICES=''))
            saved=load(out)
            if any(saved.get(k)!=req[k] for k in ('audio_sha256','model_path')):
                raise ValueError('ASR provenance mismatch')
            write(out,dict(saved,language=req['language']))
        result.pop('asr_note',None)
        # Keep the new inspection together, including when the worker returned no words.
        for key_name in _SPEECH_FIELDS:
            result.pop(key_name,None)
        result.update({k:saved[k] for k in _SPEECH_FIELDS if k in saved})
        if result.get('vad') == [] and result.get('text'):
            result['asr_note']='No speech activity detected. Listen before relying on this transcript.'
    write(folder/'evidence.json',result)
    print(key,json.dumps(result,ensure_ascii=False),flush=True)
    return result

def sample(root,key,speaker,start,end,name):
    """Only reviewed single-speaker clips can donate a reference."""
    source,info=resolve(root,key)
    bind=load(source/'binding.json')
    if set(row[1] for row in bind['dialogue'])!={ident(speaker)}:
        raise ValueError('Voice donor needs exactly this speaker')
    if not 0<=start<end<=info['facts']['duration']: raise ValueError("Out of range")
    folder=root/'voices'/ident(name or speaker)
    folder.mkdir(parents=True,exist_ok=True)
    import fcntl
    with (folder/'sample.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        _save_sample(folder,source,speaker,info,start,end)


def _save_sample(folder,source,speaker,info,start,end):
    spec=dict(speaker=speaker,video_sha256=info['sha256'],start=start,end=end)
    dst=folder/'sample.wav'
    meta=folder/'receipt.json'
    if meta.exists():
        if load(meta)!=dict(spec,sha256=digest(dst)): raise ValueError("Choose a new name for a different voice sample")
        return
    tmp=folder/f'.{os.getpid()}.part.wav'
    run('-i',source/'native.mp4','-ss',start,'-t',end-start,'-vn','-ar','32000','-ac','1',tmp)
    tmp.replace(dst)
    write(meta,dict(spec,sha256=digest(dst)))


def possible_spoken_direction(prompt, evidence):
    """Flag English phrases shared with direction, excluding actual dialogue and silent ASR."""
    if not evidence or not evidence.get('vad') or not evidence.get('text'):
        return []
    spoken = ' '.join(re.findall(r'<d>(.*?)</d>', prompt))
    direction = re.sub(r'<d>.*?</d>', ' ', prompt)
    def tokens(s):
        return re.findall(r"[a-z]+(?:'[a-z]+)?",s.lower())
    candidates = []
    for phrase in re.findall(r"[A-Za-z]+(?:[ ,’'-]+[a-zA-Z]+){2,}", evidence['text']):
        words = ' '.join(tokens(phrase))
        if len(words.split())>=3 and words in ' '.join(tokens(direction)) and words not in ' '.join(tokens(spoken)):
            candidates.append(phrase)
    return candidates
