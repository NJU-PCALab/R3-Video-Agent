"""Return short, script-free evidence from the exact final edit. No inference or scoring."""
import tempfile
from pathlib import Path
import wave

from review import run
from timeline import FPS,frame_at
from worker import digest,write,load,fingerprint


def window(root,file,reel,clock,radius):
    total=reel['facts']['frames']
    n=frame_at(clock)
    if not 0<=n<total or not 0.25<=radius<=6:
        raise ValueError('Use a time inside the cut and a radius from 0.25 to 6 seconds')
    a,b=max(0,n-round(radius*FPS)),min(total,n+round(radius*FPS)+1)
    # Include the actual frame under the playhead and its predecessor even at a one-frame cut.
    probes=sorted(set([a,a+(n-a)//3,a+2*(n-a)//3,max(a,n-1),n,
                       min(b-1,n+1),n+(b-1-n)//3,n+2*(b-1-n)//3,b-1]))
    key=fingerprint([reel['sha256'],a,b,probes])[:16]
    folder=root/'windows'/key
    folder.parent.mkdir(exist_ok=True)
    # Keep the output names and payload free of the expected line, story and model prompt.
    response=dict(frame=n,interval=[a,b],frames=probes,columns=3,
                  stills=f'windows/{key}/frames.jpg',audio=f'windows/{key}/listen.wav')
    if folder.exists():
        prior=load(folder/'window.json')
        if (prior.get('response')!=response or any(prior.get(k)!=digest(root/response[k]) for k in ('stills','audio'))):
            raise ValueError('Review window changed. Preserve the folder before rebuilding it')
        return response
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        out=Path(tmp)/'view'
        out.mkdir()
        choices='+'.join(f'eq(n,{i-a})' for i in probes)
        # Seek slightly before the first requested picture. A trim on the decoded
        # local frame count keeps the sample and the sheet on the same clock.
        seek=max(0,a-FPS)
        cmd=f"trim=start_frame={a-seek}:end_frame={b-seek},setpts=PTS-STARTPTS,"
        cmd+=f"select='{choices}',scale=384:240:force_original_aspect_ratio=decrease,"
        cmd+=f"pad=384:240:(ow-iw)/2:(oh-ih)/2,tile=3x{(len(probes)+2)//3}:padding=2"
        run('-ss',f'{seek/FPS:.9f}','-i',file,'-map','0:v:0','-an','-vf',cmd,
            '-map_metadata','-1','-q:v','2','-frames:v','1',out/'frames.jpg')
        # Read the original audio from its true origin so AAC priming cannot move a word.
        run('-i',file,'-map','0:a:0','-vn','-af',
            f'aresample=48000,atrim=start_sample={a*2000}:end_sample={b*2000},asetpts=PTS-STARTPTS',
            '-map_metadata','-1','-ac','1','-c:a','pcm_s16le',out/'listen.wav')
        with wave.open(str(out/'listen.wav'),'rb') as handle:
            if handle.getnframes()!=(b-a)*2000: raise ValueError('Truncated review audio')
        if not (out/'frames.jpg').stat().st_size or digest(file)!=reel['sha256']:
            raise ValueError('Review stream changed')
        write(out/'window.json',dict(response=response,stills=digest(out/'frames.jpg'),
                                      audio=digest(out/'listen.wav')))
        out.rename(folder)
    return response
