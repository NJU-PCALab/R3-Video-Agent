"""Publish approved ranges of several takes without changing the per-clip selection."""
from pathlib import Path
import tempfile

import cut
from cycle import final_check
from direct import ident
from review import resolve
from worker import digest, fingerprint, write
from timeline import FPS, ranges


def tracks_for(root, film, splices, journal):
    ids = [c['id'] for c in film['clips']]
    if not isinstance(splices, dict) or not splices or set(splices).difference(ids):
        raise ValueError('Supply a nonempty map of existing clip IDs')
    reviewed = {(r['clip'], r['take']): r for r in journal if r['op']=='select'}
    current = {r['clip']: r for r in journal if r['op']=='select'}
    tracks, sources = [], {}
    for cid in ids:
        if cid not in current:
            raise ValueError('Select a take before assembly: '+cid)
        edits = []
        if cid in splices:
            patch = splices[cid]
            if (not isinstance(patch,dict) or set(patch)!={'why','parts'}
                    or not isinstance(patch['why'],str) or not patch['why'].strip()
                    or not isinstance(patch['parts'],list) or not patch['parts']):
                raise ValueError('Specify why and ordered [take, in_frame, out_frame] parts for '+cid)
            for part in patch['parts']:
                if not isinstance(part,list) or len(part)!=3:
                    raise ValueError('Each part needs a take and two native frame bounds')
                take, a, b = part
                source = reviewed.get((cid,ident(take)))
                if not source:
                    raise ValueError('Use a previously selected take of '+cid)
                if (type(a)!=int or type(b)!=int or
                        not any(x<=a<b<=y for x,y in ranges(source))):
                    raise ValueError('Range outside retained native frames of '+cid+'/'+take)
                edits.append(dict(source, start=a/FPS, end=b/FPS, omit=None))
        else:
            edits.append(current[cid])
        for edit in edits:
            key = cid+'/'+edit['take']
            folder, receipt = resolve(root,key,edit)
            frames = receipt['facts'].get('frames')
            if frames and ranges(edit)[-1][1]>frames:
                raise ValueError('Range outside native footage: '+key)
            sources.setdefault(cid,{})[edit['take']] = receipt['request_sha256']
            tracks.append((folder,edit,receipt['facts']))
    return tracks, sources


def assemble(root, film, name, splices, probe):
    from audit import scan
    from post import index
    final_check(root)
    parent = root/'editions'
    dest = parent/ident(name)
    if parent.is_symlink() or dest.is_symlink() or dest.exists():
        raise ValueError('Choose a fresh edition ID')
    journal = cut.history(root)
    tracks, sources = tracks_for(root,film,splices,journal)
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent,prefix='.assemble-') as tmp:
        work = Path(tmp)
        media,timeline,facts = cut.compose(work,tracks,probe)
        checks = scan(media,facts['frames'])
        reel = dict(sha256=digest(media),facts=facts,scan=checks,timeline=timeline,
                    sources=sources,splices=splices,board=fingerprint(film))
        chapters = index(root,reel)['chapters']
        result = work/'publish'
        result.mkdir()
        write(result/'conform.json',dict(reel,manifest=fingerprint(reel)))
        write(result/'chapters.json',dict(sha256=reel['sha256'],missing=[],
              timeline=[dict(clip=c['clip'],from_frame=c['start'],to_frame_exclusive=c['end'],
                             start=c['start']/FPS) for c in chapters]))
        media.rename(result/'film.mp4')
        final_check(root)
        from direct import get_plan
        if journal!=cut.history(root) or film!=get_plan(root):
            raise ValueError('Board or selections changed during assembly')
        result.rename(dest)
    return dict(source='editions/'+name,sha256=reel['sha256'],frames=facts['frames'],
                clips=len(chapters),parts=len(timeline),attention=checks['attention'])
