"""Extract diagnostic evidence from an accepted cut. Never grant method approval."""
import argparse
from bisect import bisect_left
from collections import Counter
import fcntl
import json
from pathlib import Path

import casebook
from cut import history
from direct import ident
from prepare import content, delta
from review import resolve
from worker import fingerprint, load, write

# Fixed codebook. A trace describes a change, not an explanation for its success.
def change_type(a,b,changes,assets):
    if a.get('dialogue')!=b.get('dialogue'): return 'line_change'
    if set(changes)-{'conditions','prompt'}: return 'other_inputs'
    if 'conditions' in changes:
        if sorted(a['images'])==sorted(b['images']):
            return 'slot_order' if a['images']!=b['images'] else 'condition_change'
        return 'reference_change'
    if changes!=['prompt']: return 'unchanged'
    old,new=a.get('coverage',[]),b.get('coverage',[])
    if old and len(old)==len(new) and old!=new:
        # An observed pattern only. Other words may also have changed.
        initial={k for k in old[0]['refs'] if assets.get(k,{}).get('kind')=='set'}
        if any((set(y['refs'])-set(x['refs'])) & initial for x,y in zip(old[1:],new[1:])):
            return 'set_reanchor'
        return 'shot_bindings'
    return 'prompt_text'


def retained_counts(report,reel):
    from post import retained
    lock=report['plan']['master']
    if reel['sha256']!=lock['sha256'] or fingerprint(reel['timeline'])!=lock['timeline']:
        raise ValueError('Master no longer matches the accepted edit')
    frames=retained(report['spans'])
    if len(frames)!=report['frames'] or not frames or frames!=sorted(frames):
        raise ValueError('Invalid post clock')
    counts=Counter()
    for row in reel['timeline']:
        n=bisect_left(frames,row['to_frame_exclusive'])-bisect_left(frames,row['from_frame'])
        if n: counts[row['clip'],row['take'],row['sha256']]+=n
    if sum(counts.values())!=len(frames): raise ValueError('Incomplete edit clock')
    return counts


def extract(root,name='final'):
    from delivery import accepted
    from post import master
    root=root.resolve()
    family=ident(load(root/'.direction/family.json')['family'])
    folder=root/'post'/ident(name)
    if (root not in folder.resolve().parents or (root/'post').is_symlink() or
        any(q.is_symlink() for q in (folder,folder/'result',folder/'review.json',folder/'result/film.mp4'))):
        raise ValueError('Edition outside project')
    report,_=accepted(folder)
    _,reel=master(root,report['plan']['master']['source'])
    counts=retained_counts(report,reel)
    assets=load(root/'film.json')['assets']
    cases=[]
    skipped=[]
    seen={}
    for row in history(root):
        if row.get('op')!='remember' or 'outcome' not in row: continue
        cid=ident(row['clip'])
        topic=row['topic']
        if topic not in casebook.CHECKS:
            skipped.append(cid)
            continue
        if row['outcome'] not in ('better','mixed','worse'): raise ValueError('Unknown outcome')
        old,new=row['evidence']
        paths=[]
        kept=[]
        for t in (old,new):
            path,info=resolve(root,cid+'/'+ident(t['take']))
            if info['sha256']!=t['sha256']: raise ValueError('Mismatched take')
            if any(key[:2]==(cid,t['take']) and key[2]!=info['sha256'] for key in counts):
                raise ValueError('Retained take hash mismatch')
            paths.append(path)
            kept.append(counts[cid,t['take'],info['sha256']])
        before,after=paths
        changes=delta(before,content(load(after/'request.json')))
        if changes!=row['changes'] or 'unverified_request' in changes:
            raise ValueError('Unverified change')
        kind=change_type(load(before/'binding.json'),load(after/'binding.json'),changes,assets)
        media=[old['sha256'],new['sha256']]
        if media[0]==media[1]: raise ValueError('Duplicate media')
        proof=fingerprint([topic,media])
        result={'better':'fixed'}.get(row['outcome'],row['outcome'])
        if proof in seen:
            if seen[proof]!=result: raise ValueError('Inconsistent result for one pair')
            continue
        seen[proof]=result
        cases.append(dict(clip=cid,topic=topic,proof=proof,result=result,change=kind,frames=kept))
    return dict(story=fingerprint(family),edition=report['sha256'],cases=cases,unsupported=skipped)


def commit(data,registry=None):
    """Write only anonymous fixed-category facts, never film names, clips or review text."""
    store=casebook.STORE if registry is None else Path(registry)
    rows=[{k:r[k] for k in ('topic','proof','result','change','frames')} for r in data['cases']]
    if not rows: return 0
    payload=dict(story=data['story'],edition=data['edition'],cases=rows)
    path=store/'accepted'/(data['edition']+'.json')
    blob=dict(payload,stamp=fingerprint(payload))
    if path.exists() and load(path)==blob: return len(rows)
    store.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (store/'.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if path.exists() and load(path)!=blob: raise ValueError('Conflicting snapshot')
        if not path.exists():
            path.parent.mkdir(mode=0o700,exist_ok=True)
            write(path,blob)
            path.chmod(0o600)
    return len(rows)


def after_accept(root,name):
    if not (root/'.direction/family.json').is_file(): return {'state':'no_family'}
    try:
        data=extract(root,name)
        return dict(state='indexed',pairs=commit(data),unsupported=data['unsupported'])
    except Exception as exc:
        # Approval is already durable. A missing receipt or read-only HOME cannot undo it.
        return dict(state='pending',reason=type(exc).__name__,retry='transfer.py FILM --edition '+name+' --save')


def recover(root):
    """Retry missed snapshots from durable accept receipts, only at an idle checkpoint."""
    results={}
    try:
        if not any(r.get('op')=='remember' and r.get('topic') in casebook.CHECKS and 'outcome' in r
                   for r in history(root)): return results
        for p in sorted((root/'post').glob('*/review.json')):
            try:
                if p.is_symlink() or p.parent.is_symlink(): continue
                note=load(p)
                if note.get('decision')!='accept': continue
                name=ident(p.parent.name)
                key=ident(note['sha256'])
                if not (casebook.STORE/'accepted'/(key+'.json')).is_file():
                    results[name]=after_accept(root,name)
            except (ValueError,OSError,TypeError,KeyError,AttributeError) as exc:
                results['warning']=type(exc).__name__
    except Exception as exc:
        results['warning']=type(exc).__name__
    return results


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('films',type=Path,nargs='+')
    p.add_argument('--edition',default='final')
    p.add_argument('--save',action='store_true',help='Index verified diagnostics in the private store')
    args=p.parse_args()
    projects=[extract(root,args.edition) for root in args.films]
    if args.save:
        for data in projects: commit(data)
    print(json.dumps(projects,ensure_ascii=False))


if __name__=='__main__': main()
