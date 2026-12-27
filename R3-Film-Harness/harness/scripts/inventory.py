"""Verified asset observations and suggested shot choices, kept out of prompts."""
from copy import deepcopy
from direct import compile_clip,ident
from worker import write,load,fingerprint
from sources import image_spec,verify_image,verified_hash,voice_seconds


def observations(root):
    p=root/'asset-observations.json'
    if not p.exists():
        return {}
    return load(p)


def mark(root,film,key,view,shows,hands,state,grade,note):
    """The caller has seen the image. Do not infer a fact from the prompt."""
    import fcntl
    assets=film['assets']
    folder,spec=image_spec(root,assets,ident(key),verify=True)
    sha=verify_image(folder,spec)
    shows=list(dict.fromkeys(ident(k) for k in shows))
    owner=assets[key].get('of',key)
    if assets[key]['kind']!='frame' and owner not in shows and grade!='avoid':
        raise ValueError('Missing intended subject. Mark avoid or use the canonical ID.')
    event=dict(view=ident(view),shows=shows,hands=hands or '',state=state or '',
               grade=grade,note=note,sha256=sha,recipe=folder.name)
    with (root/'.asset-review.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        log=observations(root)
        log.setdefault(key,[]).append(event)
        write(root/'asset-observations.json',log)
    return event


def inventory(root,film,cache=None):
    if cache is None: cache={}
    assets=film['assets']
    notes=observations(root)
    out={}
    for key,row in assets.items():
        entry=out[key]=dict(kind=row['kind'],of=row.get('of',key),view=row.get('view',''),
                            parents=row.get('parents',[]),status='missing')
        try:
            folder,spec=image_spec(root,assets,key,verify=True,cache=cache)
            sha=verify_image(folder,spec,cache)
            entry.update(src=(folder/'generated.png').relative_to(root).as_posix(),sha256=sha,status='unreviewed')
            entry['review_only']=bool(row.get('review_only') or row.get('view')=='sheet')
            actual=next((e for e in reversed(notes.get(key,[]))
                         if e.get('sha256')==sha and e.get('recipe')==folder.name),None)
            if actual:
                entry.update(actual=actual,status=actual['grade'])
            elif notes.get(key):
                entry['status']='changed'
        except FileNotFoundError:
            pass
        except (ValueError,KeyError,TypeError,OSError):
            entry['status']='verify'
    return out


def voice_rows(root,film,cache=None):
    """Only names requested by the plan or enabled in its voice bank."""
    if cache is None: cache={}
    rows={}
    uses={}
    for clip in film['clips']:
        for owner,sample in clip.get('voices',{}).items():
            if sample:uses.setdefault((owner,sample),[])
    for owner,tones in film.get('voice_bank',{}).items():
        for tone,sample in tones.items():
            if sample:uses.setdefault((owner,sample),[]).append(tone)
    for (owner,name),tones in uses.items():
        path=root/'voices'/ident(name)
        entry=dict(speaker=owner,name=name,tones=tones,status='missing')
        rows.setdefault(owner,[]).append(entry)
        try:
            info=load(path/'receipt.json')
            wav=path/'sample.wav'
            if info['speaker']!=owner or info['sha256']!=verified_hash(wav,cache):
                entry['status']='verify'
                continue
            seconds=voice_seconds(wav,info,cache)
            entry.update(status='available',src=wav.relative_to(root).as_posix(),seconds=round(seconds,3))
        except FileNotFoundError:
            pass
        except (ValueError,KeyError,TypeError,OSError):
            entry['status']='verify'
    return rows


def choose(items,owner,want):
    """Unseen material cannot win a ranking. A conflicting state is never a fallback."""
    if isinstance(want,str): want={'view':want}
    if not isinstance(want,dict) or set(want)-{'view','hands','state','avoid'}:
        raise ValueError('Use a view or {view, hands, state, avoid} for each subject')
    if not isinstance(want.get('avoid',[]),list):
        raise ValueError('avoid is a list of visible object or person IDs')
    options=[]
    for key,row in items.items():
        if row['of']!=owner or row['kind']!=items[owner]['kind'] or row.get('review_only'):
            continue
        if row['status'] not in ('keep','limit'):
            continue
        actual=row['actual']
        if owner not in actual['shows'] or set(want.get('avoid',[]))&set(actual['shows']):
            continue
        if any(want.get(k) and actual[k]!=want[k] for k in ('hands','state')):
            continue
        requested=want.get('view')
        match=not requested or actual['view']==requested
        # Only the director can approve a second-choice image.
        options.append(((not match,row['status']!='keep',key!=owner,key),key))
    if not options: return None,'no_checked_match'
    rank,key=min(options)
    if items[key]['view'] and items[key]['view']!=items[key]['actual']['view']:
        return key,'review_view_label'
    return key,('check_angle' if rank[0] else 'check_limits' if rank[1] else 'match')


def assets_report(root,film,focus=None,apply=False):
    cache={}
    review=fingerprint(observations(root)) if apply else None
    items=inventory(root,film,cache)
    voices=voice_rows(root,film,cache)
    if focus and not any(c['id']==focus for c in film['clips']):
        raise ValueError('Unknown clip')
    if apply and not focus:
        raise ValueError('Apply to a single reviewed clip with --clip ID')
    updated=deepcopy(film)
    warnings=[]
    routing=[]
    for c in updated['clips']:
        if focus and c['id']!=focus: continue
        plan=compile_clip(updated,c)
        if focus:
            for k in plan['images']:
                if k in plan.get('pins',{}) and items[k].get('sha256')!=plan['pins'][k]:
                    warnings.append([k,'outdated_pin'])
                if items[k]['status']!='keep':
                    warnings.append([k,items[k]['status']])
            for k,name in plan['voices'].items():
                if not any(v['name']==name and v['status']=='available' for v in voices.get(k,[])):
                    warnings.append([name,'voice_unavailable'])
        for i,shot in enumerate(c['shots'],1):
            if shot.get('frame') and shot.get('offscreen'):
                ref=shot['frame']
                k=ref if isinstance(ref,str) else ref['image']
                for actor in sorted(set(shot['offscreen']) & set(items[k].get('actual',{}).get('shows',[]))):
                    warnings.append([c['id'],i,k,actor,'visible_in_frame_but_offscreen'])
            for owner,want in shot.get('want',{}).items():
                key,reason=choose(items,owner,want)
                chosen=shot.get('refs',{}).get(owner,owner)
                route=dict(clip=c['id'],shot=i,subject=owner,current=chosen,choice=key,reason=reason)
                routing.append(route)
                if reason!='match':
                    warnings.append([c['id'],i,owner,reason])
                elif key not in (chosen if isinstance(chosen,list) else [chosen]):
                    warnings.append([c['id'],i,owner,'review_current_choice'])
                if not apply or reason!='match' or owner in shot.get('refs',{}):
                    continue
                shot.setdefault('refs',{})[owner]=key
                shot.setdefault('pins',{})[key]=items[key]['sha256']
                route['updated']=True
    change=film!=updated
    if change:
        for c in updated['clips']:
            if c['id']==focus:compile_clip(updated,c)
        from kit import save_edit
        save_edit(root,film,updated,review=review)
        fresh=assets_report(root,updated,focus)
        fresh.update(applied=True,choices=routing)
        return fresh
    if focus:
        selected={items[k]['of'] for k in plan['images']} | {r['subject'] for r in routing}
        items={k:v for k,v in items.items() if v['of'] in selected}
        cast={k for _,k,_ in plan['dialogue']}
        voices={k:v for k,v in voices.items() if k in cast}
    return dict(assets={k:dict(planned=v['view'],status=v['status'],
                               **({a:v['actual'][a] for a in ('view','shows','state','hands','note')} if v.get('actual') else {}))
                        for k,v in items.items()},voices=voices,choices=routing,warnings=warnings,applied=change)


def conflicts(root,film,clip,plan,cache=None):
    """Honor explicit shot choices without imposing quality gates on older films."""
    if cache is None: cache={}
    if 'review' not in cache: cache['review']=observations(root)
    log=cache['review']
    issues=[]
    for n,q in enumerate(clip['shots'],1):
        for owner,need in q.get('want',{}).items():
            choice=q.get('refs',{}).get(owner)
            if not choice:
                issues.append((n,owner))
                continue
            for k in choice if isinstance(choice,list) else [choice]:
                if k not in log: continue  # A remote mirror checks bytes via the plan's pins.
                row=current_review(root,film,k,log,cache)
                if not row or owner not in row['shows'] or (isinstance(need,dict) and
                    (any(need.get(t) and need[t]!=row.get(t) for t in ('hands','state')) or
                     set(need.get('avoid',[])) & set(row['shows']))):
                    issues.append((n,k))
    for k in plan['images']:
        if k in log:
            seen=current_review(root,film,k,log,cache) or {}
            pin=plan.get('pins',{}).get(k)
            if seen.get('grade')=='avoid' or (pin and pin!=seen.get('sha256')):
                issues.append((0,k))
            if seen.get('view') and film['assets'][k].get('of') and not film['assets'][k].get('provides'):
                if film['assets'][k].get('view',seen['view'])!=seen['view']:
                    issues.append((0,k))
    return list(dict.fromkeys(issues))


def current_review(root,film,k,log,cache):
    if ('review',k) not in cache:
        cache['review',k]=None
        try:
            folder,spec=image_spec(root,film['assets'],k,verify=True,cache=cache)
            sha=verify_image(folder,spec,cache)
            cache['review',k]=next((e for e in reversed(log[k])
                if e['recipe']==folder.name and e['sha256']==sha),None)
        except (ValueError,KeyError,TypeError,OSError):
            pass
    return cache['review',k]


def check_choices(root,film,c,plan):
    issues=conflicts(root,film,c,plan)
    if issues:
        raise ValueError(f"Review assets for {c['id']}: {issues[:4]}. Resolve the explicit choice or remove an obsolete want.")
