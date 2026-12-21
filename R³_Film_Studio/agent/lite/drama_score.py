"""Spot sparse cues against committed frames and deliver an independent music mix."""
import os
import math
import sys
from array import array
import wave

from .storage import key, read, sha, write, Pending, Unavailable


def spot(agent, rows):
    beats = [{'id': r['clip']['id'], 'action': r['clip'].get('action'),
              'dialogue': r['clip'].get('dialogue'), 'frames': r['receipt']['frames']} for r in rows]
    return agent.artifact('score_spotting', lambda: agent.models.json('music/spotting',
        'Spot one or at most two separated instrumental cues for the finished story. Select the exact clip where '
        'an earned reveal, reversal or emotional low lands. Keep clues that depend on audible sound clear. '
        'Omit a cue if silence is stronger. Return {"cues":[{"clip_id":"existing id","reason":"why here",'
        '"prompt":"specific English instrumental textures, rhythm and ending"}]}. No lyrics or named artists.',
        {'story': agent.source, 'edited_sequence': beats}, provider='doubao', max_tokens=1600))


def windows(plan, rows):
    positions = {r['clip']['id']: i for i, r in enumerate(rows)}
    cues = []
    for c in plan.get('cues', []):
        if not isinstance(c, dict) or not isinstance(c.get('clip_id'), str):
            continue
        i = positions.get(c['clip_id'])
        if i is None or any(abs(i-j) < 3 for j, _ in cues):
            continue
        if all(isinstance(c.get(k), str) and c[k].strip() for k in ('prompt', 'reason')):
            cues.append((i, c))
        if len(cues) == 2:
            break
    return sorted(cues)


def mix_window(dry, music, rate=32000):
    # Interleaved, native-endian signed 16-bit stereo PCM.
    n = len(dry) // 2
    if len(music) < len(dry):
        raise Unavailable('Music stem shorter than cue')
    rms = math.sqrt(sum(int(x)*x for x in music[:len(dry)]) / max(1,len(dry))) / 32768
    if rms < .0001:
        raise Unavailable('Silent music stem')
    scale = min(3., .043/rms)
    mixed = array('h', dry)
    step = max(1,rate//50)
    last = 1.
    for start in range(0,n,step):
        end = min(n,start+step)
        block = dry[2*start:2*end]
        level = math.sqrt(sum(int(v)*v for v in block)/len(block))/32768
        goal = min(1/(1+12*level),last+.04)
        for t in range(start,end):
            fade = min(1.,t/(rate*.45),(n-1-t)/(rate*.8))
            gain = scale*fade*(last+(goal-last)*(t-start+1)/(end-start))
            for k in (2*t,2*t+1):
                mixed[k] = max(-32768,min(32767,round(dry[k]+music[k]*gain)))
        last = goal
    return mixed


def build(agent, dry):
    rows, media = agent.s.data['selected'], agent.media
    folder = agent.s.run / 'delivery' / 'score'
    folder.mkdir(parents=True, exist_ok=True)
    cache = folder / 'receipt.json'
    previous = read(cache, attempts=1)
    if previous and previous.get('dry_sha256') == dry['sha256']:
        if previous.get('status') != 'mixed' or sha(previous['path']) == previous['sha256']:
            return previous
        raise Unavailable('Scored delivery differs from its receipt')
    selected = windows(spot(agent, rows), rows)
    stems = {}
    decisions = []
    def pcm(path):
        blob = media.command([media.ffmpeg, '-v','error','-i',path,'-map','0:a:0','-ar','32000',
                              '-ac','2','-f','s16le','-'])
        samples = array('h', blob)
        if sys.byteorder != 'little': samples.byteswap()
        return samples
    for index, cue in selected:
        agent.s.check_stop()
        frames = rows[index]['receipt']['frames']
        cue_key = key([cue, dry['sha256']])
        spec = {'role':'score', 'generator':'music', 'kind':'audio', 'seconds':max(12,frames/24+2),
                'prompt':cue['prompt'] + '. Instrumental underscore only. No human voice, humming, speech or lyrics.'}
        stem = media.audio('postscore_'+cue_key, spec, seed=int(cue_key[:7],16))
        track = stem.get('full_path',stem['path'])
        check = agent.artifact('score_listen_'+cue_key, lambda: agent.advisory('music/listen/'+cue_key,
            'Listen. Return {"instrumental":true|false,"clean":true|false,"observation":"what you heard"}. '
            'Reject voices, silence and audible defects.', {},provider='gemini',
            media=[{'path':track,'label':'Actual generated music'}],max_tokens=800))
        entry = {**cue,'source':track,'source_sha256':sha(track),'review':check}
        if check.get('clean') is True and check.get('instrumental') is True:
            stems[index] = pcm(track)
            entry['accepted'] = True
        else:
            entry['accepted'] = False
        decisions.append(entry)
    receipt = {'dry_sha256':dry['sha256'],'dry_path':dry['path'],'cues':decisions}
    if not stems:
        receipt['status'] = 'no_accepted_cues' if decisions else 'no_cues'
        write(cache, receipt)
        return receipt
    wav = folder/'mix.wav'
    frames_done = 0
    with wave.open(str(wav), 'wb') as out:
        out.setparams((2, 2, 32000, 0, 'NONE', 'not compressed'))
        for i, row in enumerate(rows):
            src = row['receipt']
            if sha(src['audio_path']) != src['audio_sha256']:
                raise Unavailable('Selected PCM differs from receipt')
            start = round(frames_done*32000/24)
            frames_done += src['frames']
            n = round(frames_done*32000/24) - start
            native = pcm(src['audio_path'])
            if len(native)//2 < n-1340:
                raise Unavailable('Missing native PCM at cue assembly')
            native = native[:2*n]
            native.extend(array('h',[0])*max(0,2*n-len(native)))
            samples = mix_window(native,stems[i]) if i in stems else native
            if sys.byteorder != 'little': samples.byteswap()
            out.writeframes(samples.tobytes())
    tmp, video = folder/'final_scored.part.mp4',folder/'final_scored.mp4'
    media.command([media.ffmpeg,'-y','-v','error','-i',dry['path'],'-i',wav,'-map','0:v:0','-map','1:a:0',
                   '-c:v','copy','-c:a','aac','-b:a','192k','-movflags','+faststart',tmp])
    def video_digest(path):
        return media.command([media.ffmpeg,'-v','error','-i',path,'-map','0:v:0','-c:v','copy',
                              '-f','hash','-hash','sha256','-']).decode().strip()
    result = media.probe(tmp)
    if (result['frames']!=dry['frames'] or result['fps']!=dry['fps'] or result['audio_streams']!=1
            or video_digest(tmp)!=video_digest(dry['path'])):
        raise Unavailable('Scored copy failed picture verification')
    os.replace(tmp,video)
    receipt.update(result,path=str(video),status='mixed',mix_pcm_sha256=sha(wav))
    write(cache,receipt)
    return receipt


def after_dry_delivery(agent, dry):
    """An optional music failure cannot prevent reporting an already verified dry film."""
    try:
        return build(agent, dry)
    except (Unavailable, Pending) as exc:
        outcome = {'status':'deferred' if isinstance(exc, Pending) else 'unavailable',
                   'reason':str(exc), 'dry_sha256':dry['sha256'], 'dry_path':dry['path']}
        agent.s.warning('post_score',str(exc))
        write(agent.s.run/'delivery/score/deferred.json',outcome)
        return outcome
