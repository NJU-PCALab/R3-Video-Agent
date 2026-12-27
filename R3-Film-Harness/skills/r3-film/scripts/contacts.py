"""Frame-by-frame native review. PCM energy rises are listening cues only."""
from array import array
import html
import json
import math
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

from review import resolve, run
from worker import write


def _rises(levels, start, end):
    """10 ms RMS bins starting at native zero. Compare with the preceding 50 ms."""
    floor = max(-65, max(levels[int(start * 100):], default=-90) - 18)
    peaks = []
    for i in range(max(2, int(start * 100)), len(levels)):
        t = (i + .5) / 100
        if not start <= t < end or levels[i] < floor:
            continue
        rise = levels[i] - median(levels[max(0, i - 5):i])
        if rise < 8:
            continue
        # Keep a single strong attack when consecutive windows rise together.
        if peaks and i - peaks[-1][0] < 8:
            if levels[i] <= levels[peaks[-1][0]]:
                continue
            peaks.pop()
        peaks.append((i, rise))
    cues = []
    for i, rise in peaks:
        t = (i + .5) / 100
        cues.append(dict(start=max(start, round(t - .08, 3)), peak=t,
                         end=min(end, round(t + .08, 3)), rise_db=round(rise, 1),
                         rms_dbfs=round(levels[i], 1)))
    return cues


def _audio(media, start, end):
    # Keep earlier PCM for the baseline at the left edge. Pool both channels'
    # energy so opposite phases don't cancel in a mono downmix.
    raw = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-i', str(media), '-map', '0:a:0',
        '-af', f'aresample=24000:first_pts=0,atrim=end_sample={round(end * 24000)}',
        '-ac', '2', '-f', 's16le', '-'], timeout=90)
    samples = array('h', raw)
    if sys.byteorder != 'little':
        samples.byteswap()
    levels = []
    for pos in range(0, len(samples) - 479, 480):
        energy = sum(x * x for x in samples[pos:pos + 480]) / 480
        levels.append(10 * math.log10(max(energy, 1) / 32768**2))
    return _rises(levels, start, end)


def _page(key, sheets, cues):
    parts = ['''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>R³ · Native frames</title>
<style>body{background:#141719;color:#eef1f3;font:15px system-ui;margin:2em}
section{position:relative}img{display:block;width:100%}
div{position:absolute;inset:0;display:grid;grid-template:repeat(6,1fr)/repeat(4,1fr)}
span{cursor:pointer;font:clamp(9px,1vw,14px) monospace;background:linear-gradient(#111c,transparent 35%);padding:3px}
span:focus,span:hover,span.current{outline:2px solid #feb375;outline-offset:-3px}
article{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:20px;background:#141719;padding:10px 0}
video{display:block;width:min(46%,520px);max-height:28vh}button{padding:8px 11px;background:#26353c;color:white;border:1px solid #697883;border-radius:6px;cursor:pointer;margin:2px}
button:hover{color:#ffc186}h1{font-size:21px;overflow-wrap:anywhere}
@media(max-width:720px){body{margin:10px}article{display:block}video{width:100%}button{font-size:11px;padding:6px}main{font-size:12px}span{padding:2px 0}}
.hot{color:#ffcc72}h2{font-size:16px}main{max-width:1792px;margin:auto}</style><main>''',
             f'<h1>{html.escape(key)} · 24 fps</h1>',
             '<p>点击画面定位到对应原片帧。选中后用左右键逐帧查看，帧号从 0 开始。橙色标记原声能量突升所在帧。请核对前后画面和实际声音。</p>',
             f'<article><video controls playsinline preload="metadata" src="../../takes/{html.escape(key)}/native.mp4"></video><aside><b id="time"></b><p>点击回听声音突升点</p>'+
             ''.join(f'<button data-listen="{point["peak"]}">{point["peak"]:.3f} s</button>' for point in cues)+'</aside></article>',
             '<p>候选时间窗（秒）　' + '　'.join(
                 f'{p["start"]:.3f}–{p["end"]:.3f}' for p in cues) + ('无' if not cues else '') + '</p>']
    peaks = {int(p['peak'] * 24) for p in cues}
    for sheet in sheets:
        a, b = sheet['from_frame'], sheet['until_frame']
        name = Path(sheet['path']).name
        parts.append(f'<h2>{a}–{b - 1} · {a / 24:.3f}–{b / 24:.3f} s</h2>'
                     f'<section><img src="{name}" alt="frames {a}–{b-1}"><div>')
        for i in range(a, b):
            mark = 'hot' if i in peaks else ''
            parts.append(f'<span role="button" tabindex="0" data-frame="{i}" class="{mark}">{i} · {i / 24:.3f}s</span>')
        parts.append('</div></section>')
    return ''.join(parts) + '''</main><script>
const v=document.querySelector('video'),cells=[...document.querySelectorAll('[data-frame]')];
function seek(el){if(!el)return;v.pause();v.currentTime=(Number(el.dataset.frame)+0.5)/24;el.focus({preventScroll:true})}
const show=()=>{const n=Math.floor(v.currentTime*24);document.getElementById('time').textContent='原片第 '+n+' 帧　'+v.currentTime.toFixed(3)+' s';for(let c of cells)c.classList.toggle('current',Number(c.dataset.frame)===n)};
v.ontimeupdate=show;v.onseeked=show;v.onloadedmetadata=()=>{v.currentTime=Number(cells[0].dataset.frame)/24};
cells.forEach((el,i)=>{
 el.onclick=()=>seek(el);
 el.onkeydown=e=>{let d={'ArrowLeft':-1,'ArrowRight':1,' ':0,'Enter':0}[e.key];if(d!==undefined){e.preventDefault();seek(cells[i+d])}}
});
for(let el of document.querySelectorAll('button[data-listen]'))el.onclick=()=>{v.currentTime=Math.max(0,Number(el.dataset.listen)-.4);v.play().catch(()=>{})};
</script>'''


def contacts(root, key, start, end):
    """Include every source frame whose timestamp lies in [start, end)."""
    if not 0 <= start < end or end - start > 6 or not math.isfinite(end):
        raise ValueError('Choose up to six seconds of native video')
    folder, info = resolve(root, key)
    media = folder / 'native.mp4'
    probe = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
        'stream=avg_frame_rate:frame=best_effort_timestamp_time', '-of', 'json', str(media)], timeout=90))
    frames = probe['frames']
    if probe['streams'][0]['avg_frame_rate'] != '24/1' or any(
            abs(float(f['best_effort_timestamp_time']) - i / 24) > .001 for i, f in enumerate(frames)):
        raise ValueError('Expected a zero-based constant 24 fps source')
    first = math.ceil(start * 24)
    until = min(len(frames), math.ceil(end * 24))
    if first >= until or end > len(frames) / 24 + 1e-6:
        raise ValueError('Choose an interval containing frames within the original video')
    cues = _audio(media, start, end)
    base = root / 'contacts'
    base.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base) as scratch:
        work = Path(scratch)
        dest = base / f'{folder.parent.name}-{first}-{until}-{work.name}'
        vf = (f'trim=start_frame={first}:end_frame={until},setpts=PTS-STARTPTS,'
              'scale=448:336:force_original_aspect_ratio=decrease:force_divisible_by=2,tile=4x6')
        run('-i', media, '-map', '0:v:0', '-vf', vf, '-fps_mode', 'passthrough',
            '-threads', '2', '-compression_level', '2', work / '%02d.png')
        sheets = []
        for n, a in enumerate(range(first, until, 24), 1):
            name = f'{n:02d}.png'
            if not (work / name).stat().st_size:
                raise ValueError('Missing frame sheet')
            sheets.append(dict(path=str((dest / name).relative_to(root)),
                               from_frame=a, until_frame=min(a + 24, until)))
        take = f'{folder.parent.name}/{folder.name}'
        report = dict(key=take, video_sha256=info['sha256'], request_sha256=info['request_sha256'],
                      start=start, end=end, fps=24, index=str((dest / 'index.html').relative_to(root)),
                      sheets=sheets, transients=cues)
        (work / 'index.html').write_text(_page(take, sheets, cues), encoding='utf-8')
        write(work / 'report.json', report)
        work.rename(dest)
    return report
