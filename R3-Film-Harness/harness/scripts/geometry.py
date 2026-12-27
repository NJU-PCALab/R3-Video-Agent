"""Flag a staging risk, never infer a physical defect from words or a cut score."""
import re
from worker import digest
from review import run

SUPPORT=re.compile(r'\b(?:tables?|tabletop|counter(?:top)?|desks?|chairs?|benches|bench|beds?|sofa|couch|stool|altar|railing|balustrade|windowsill|worktop|barrier|sits?|seated|kneel(?:ing|s)?|straddles?)\b|桌|案几|矮案|书案|柜台|椅|长凳|床|榻|栏杆|坐在|跪坐|沙发',re.I)

def risks(film,clip):
    assets=film.get('assets',{})
    spans=[]
    start=0
    for i,s in enumerate(clip['shots'],1):
        end=start+float(s.get('s',0))
        text=' '.join(str(s.get(k,'')) for k in ('view','camera','land_on','cut_on','cn'))
        owners=[assets.get(name,{}) for name in re.findall(r'@([\w-]+)',text,re.ASCII)]
        if ('body_occlusion' in clip.get('topics',[]) or
            SUPPORT.search(text) or any(SUPPORT.search(str(a.get('look',''))) for a in owners if a.get('kind')=='set')):
            spans.append([i,round(start,3),round(end,3)])
        start=end
    return spans

def panel(d,receipt,spans,cuts):
    """Five samples per flagged view including both edges, in native frame order."""
    count=int(receipt['facts']['frames'])
    marks=sorted({round(float(t)*24) for t in (cuts or []) if 0<float(t)<count/24})
    def locate(t):
        frame=round(t*24)
        return min((n for n in marks if abs(frame-n)<=10),key=lambda n:abs(n-frame),default=frame)
    samples=[]
    for i,left,right in spans:
        a=max(0,min(count-1,locate(left)))
        b=min(count-1,max(a,locate(right)-1))
        samples.extend(round(a+(b-a)*q/4) for q in range(5))
    ids=sorted(set(samples))
    select='+'.join('eq(n\\,%d)'%i for i in ids)
    dest=d/'geometry.jpg'
    run('-i',d/'native.mp4','-vf',f'select={select},scale=368:-2,tile=5x{(len(ids)+4)//5}:padding=2',
        '-frames:v','1','-q:v','2',dest)
    return dict(shots=[s[0] for s in spans],frames=ids,sheet=dest.name,sha256=digest(dest))
