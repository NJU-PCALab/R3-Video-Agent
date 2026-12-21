"""Use available overscan to remove persistent bright edge strips, with one crop per take."""
import subprocess
from collections import Counter

def strip_width(rows):
    for n,row in enumerate(rows):
        if sum(v >= 227 for v in row)<len(row)*.90:
            if not n or n>24: return 0
            # A sharp line across a nonwhite scene, not a fade or a uniform sky.
            return n if sum(v < 202 for v in row)>=len(row)*.35 else 0
    return 0

def detect(raw, size):
    length=160*size
    widths=[Counter(),Counter()]
    for start in range(0,len(raw)-length+1,length):
        rows=[raw[start+i*160:start+i*160+160] for i in range(size)]
        for counts,edge in zip(widths,(rows,rows[::-1])):
            w=strip_width(edge[:26])
            if w: counts[w]+=1
    return [max((n for n,hits in side.items() if hits>=2), default=0) for side in widths]

def crop(ffmpeg,source,info,w,h,enabled):
    default=f'crop={w}:{h},setsar=1'
    if not enabled: return default
    vertical=info['height']-h>=info['width']-w
    dim=info['height'] if vertical else info['width']
    margin=dim-(h if vertical else w)
    if margin<2: return default
    vf='fps=4,'+('' if vertical else 'transpose=1,')+'scale=160:ih:flags=area,format=gray'
    try:
        data=subprocess.run([str(ffmpeg),'-nostdin','-v','error','-threads','1','-i',str(source),
             '-an','-vf',vf,'-frames:v','60','-f','rawvideo','pipe:1'],
             capture_output=True,timeout=30,check=True).stdout
    except (OSError,subprocess.SubprocessError):
        return default
    a,b=[(x+1)//2*2 for x in detect(data,dim)]
    if a+b>margin or not(a or b): return default
    shift=min(max(2*(margin//4),a),margin-b)
    xy=f'(iw-ow)/2:{shift}' if vertical else f'{shift}:(ih-oh)/2'
    return f'crop={w}:{h}:{xy},setsar=1'
