"""One 24 fps clock for the cut, its native sources and revision scope."""
from decimal import Decimal
import re

import cut
from direct import ident
from worker import digest, fingerprint, load

FPS = 24


def frame_at(value):
    """A decimal media time selects the frame under the playhead, not the nearest frame."""
    if re.fullmatch(r'\d+f', value):
        return int(value[:-1])
    if not re.fullmatch(r'(?:\d+:){0,2}\d+(?:\.\d+)?', value):
        raise ValueError('Use seconds, M:SS, H:MM:SS or an exact frame like 1806f')
    t = Decimal(0)
    for i, part in enumerate(value.split(':')):
        n = Decimal(part)
        if i and n >= 60:
            raise ValueError('Invalid clock field')
        t = t * 60 + n
    return int(t * FPS)


def ranges(edit):
    """Native half-open spans. Use exactly the same rounding as cut.prepare_part."""
    kept = [(round(span['start'] * FPS), round(span['end'] * FPS)) for span in cut.spans(edit)]
    if any(a < 0 or b <= a for a, b in kept) or any(u >= v for (_, u),(v, _) in zip(kept,kept[1:])):
        raise ValueError('Invalid source spans')
    return kept


def parts(edit):
    cursor = edit['from_frame']
    for a,b in ranges(edit):
        yield (cursor, cursor+b-a, a, b)
        cursor += b-a


def to_source(edit, frame):
    return next((a+frame-left for left,right,a,_ in parts(edit) if left <= frame < right), None)


def to_cut(edit, native):
    return next((left+native-a for left,_,a,b in parts(edit) if a <= native < b), None)


def crop_at(edit, frame):
    crop = edit.get('crop')
    if not crop:
        return None
    a,b,*rect = ([0]+list(crop)) if len(crop)==5 else crop
    return rect if a <= frame < b else None


def picture(edit):
    """Ignore editorial notes and input timestamps which round to the same frame."""
    visible=[]
    crop=edit.get('crop')
    if crop:
        c,d,*rect=([0]+list(crop)) if len(crop)==5 else crop
        visible=[(max(a,c),min(b,d),rect) for a,b in ranges(edit) if max(a,c)<min(b,d)]
    return (edit['take'],edit['sha256'],ranges(edit),visible,float(edit.get('gain_db',0)))


def stamp(reel):
    return fingerprint({k:reel[k] for k in ('timeline','missing','facts','sha256')})


def read_cut(root, name, verify=True):
    folder=root/'cuts'/ident(name)
    reel=load(folder/'edit.json')
    try:
        if 'manifest_sha256' in reel and stamp(reel)!=reel['manifest_sha256']:
            raise ValueError('Export metadata changed')
        if not isinstance(reel['missing'], list) or not reel['timeline']:
            raise ValueError('No timeline')
        file=folder/('preview.mp4' if reel['missing'] else 'film.mp4')
        cursor=0
        seen=set()
        for e in reel['timeline']:
            cid=ident(e['clip'])
            ident(e['take'])
            if cid in seen or type(e['from_frame']) is not int or e['from_frame']!=cursor:
                raise ValueError('Duplicate or discontinuous timeline entry')
            seen.add(cid)
            cursor+=sum(b-a for a,b in ranges(e))
            if type(e['to_frame_exclusive']) is not int or cursor!=e['to_frame_exclusive']:
                raise ValueError('Retained frames and final timeline differ')
            picture(e)
        if seen.intersection(reel['missing']) or reel['facts']['frames']!=cursor:
            raise ValueError('Export coverage mismatch')
        if not file.is_file() or not file.stat().st_size or verify and digest(file)!=reel['sha256']:
            raise ValueError('Missing or changed export media')
    except (KeyError,TypeError,IndexError,ArithmeticError,AttributeError) as exc:
        raise ValueError('Invalid edit record') from exc
    return file,reel


def joins(entries):
    """An interior skip also makes a new join. Absolute timeline shifts are not new joins."""
    refs={}
    prev=None
    for e in entries:
        for (a, b) in ranges(e):
            def endpoint(n):
                return (e['clip'],e['take'],e['sha256'],n,crop_at(e,n),e.get('gain_db',0))
            if prev:
                refs[(prev[0],e['clip'])]=[prev,endpoint(a)]
            prev=endpoint(b-1)
    return refs


def changes(reel, film, picks):
    was=reel['timeline']
    old={e['clip']:e for e in was}
    ids=[c['id'] for c in film['clips']]
    # Do not invent a direct join through an unselected gap.
    new_edges={}
    group=[]
    for k in ids + [None]:
        if k in picks:
            group.append(picks[k])
        elif group:
            new_edges.update(joins(group))
            group=[]
    old_edges=joins(was)
    diff=dict(added=[k for k in ids if k not in old], removed=[k for k in old if k not in ids],
              unselected=[k for k in ids if k not in picks],
              changed=[k for k in ids if k in old and k in picks and picture(old[k])!=picture(picks[k])],
              reordered=[k for k in old if k in ids]!=[k for k in ids if k in old],
              review_joins=[list(key) for key,v in new_edges.items() if old_edges.get(key)!=v])
    return {k:v for k,v in diff.items() if v}


def cut_index(root,film,picks,verify=True):
    for path in sorted((root/'cuts').glob('*/edit.json'),key=lambda p:p.stat().st_mtime_ns,reverse=True):
        name=path.parent.name
        if name.startswith('.'):
            continue
        try:
            file,reel=read_cut(root,name,verify)
            diff=changes(reel,film,picks)
            state='partial' if reel['missing'] else ('outdated' if diff else 'current')
            yield dict(name=name,state=state,diff=diff,frames=reel['facts']['frames']),file,reel
        except (OSError,KeyError,ValueError,TypeError,AttributeError,OverflowError):
            yield dict(name=name,state='unverified'),None,None
