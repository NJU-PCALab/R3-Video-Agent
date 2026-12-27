"""Trace an authored story event to a witnessed frame, without modifying the screenplay."""
import math

from cut import history, record, selected
from timeline import to_cut,read_cut
from review import resolve
from timeline import ranges
from worker import fingerprint,load


def edit_id(e):
    return fingerprint({k:e.get(k) for k in (
        'clip','take','sha256','start','end','omit','crop','gain_db')})


def retained(edit,at):
    return (type(at) in (float,int) and math.isfinite(at) and
            any(a/24<=at<b/24 for a,b in ranges(edit)))


def subject(root,key,at):
    folder,info=resolve(root,key)
    cid=folder.parent.name
    edit=selected(root).get(cid)
    if not edit or (folder.name,info['sha256'])!=(edit['take'],edit['sha256']):
        raise ValueError('Use the explicitly selected take')
    if edit.get('plan') and edit['plan']!=fingerprint(load(folder/'binding.json')):
        raise ValueError('Selected binding changed')
    if not retained(edit,at):
        raise ValueError('Evidence time outside the retained edit')
    return dict(clip=cid,edit=edit_id(edit),take=folder.name,sha256=info['sha256'],seconds=at)


def observed(events,picks):
    # Logging order is not screen order. For the same time allow an explicit correction.
    facts={}
    last={}
    for e in events:
        cid=e['clip']
        if e['op']!='observe' or cid not in picks or e.get('edit')!=edit_id(picks[cid]):
            continue
        t=e.get('seconds')
        if not retained(picks[cid],t):
            continue
        for name,value in e['facts'].items():
            if t>=last.get((cid,name),-1):
                last[cid,name]=t
                facts.setdefault(cid,{})[name]=value
    return facts


def index(film):
    goals,uses={},{}
    for i,c in enumerate(film['clips']):
        for j,shot in enumerate(c['shots'],1):
            spec=shot.get('story')
            if not isinstance(spec,dict): continue
            goal=spec.get('event')
            if isinstance(goal,str) and goal.strip():
                # A retitled event or rewritten purpose needs another look. No model request is affected.
                row=(c['id'],j,fingerprint([c['id'],goal,spec.get('change'),shot.get('view'),shot.get('lines')]))
                goals[goal]=row if goal not in goals else None
            reasons=spec.get('because',[])
            if isinstance(reasons,list):
                for key in reasons:
                    if isinstance(key,str):
                        uses.setdefault(key,[]).append((c['id'],j,goal if isinstance(goal,str) else None))
    return goals,uses


def witness(root,film,args):
    goal=index(film)[0].get(args.event)
    if not goal:
        raise ValueError('Use the exact name of one unique shot.story.event')
    source=subject(root,args.key,args.at)
    if source['clip'] not in {c['id'] for c in film['clips']}:
        raise ValueError('Use a clip still on the board')
    return record(root,'witness',event=args.event,result=args.result,note=args.note,
                  purpose=goal[2],**source)


def review(root,film,focus=None,*,events=None,picks=None,invalid=(),cut=None):
    """Check first use in playback order. A later completion never repairs an earlier reaction."""
    planned={c['id']:i for i,c in enumerate(film['clips'])}
    if focus and focus not in planned: raise ValueError('Unknown clip')
    goals,uses=index(film)
    if not goals: return []
    if events is None: events=history(root)
    if picks is None: picks={e['clip']:e for e in events if e['op']=='select'}
    ranks=planned
    if cut is not None:
        _,reel=read_cut(root,cut)
        picks={e['clip']:e for e in reel['timeline']}
        ranks={cid:i for i,cid in enumerate(picks)}
    latest={}
    for e in events:
        if e['op']=='witness':
            latest[e.get('event')]=e
    damaged=set(invalid)
    checked=set()
    results={}
    for goal,spec in goals.items():
        if not spec:
            results[goal]=dict(event=goal,state='ambiguous',planned=None)
            continue
        src,j,signature=spec
        item=dict(event=goal,planned=f'{src}.{j}',state='unseen' if src in picks else ('omitted' if cut else 'planned'))
        proof=latest.get(goal)
        if proof:
            cid=proof['clip']
            edit=picks.get(cid)
            if cid in ranks and edit and proof.get('edit')==edit_id(edit) and proof.get('purpose')==signature and retained(edit,proof.get('seconds')):
                if cid not in damaged and cid not in checked:
                    try:
                        _,info=resolve(root,cid+'/'+edit['take'],edit)
                        if info['sha256']!=edit['sha256']: damaged.add(cid)
                    except (OSError,ValueError,KeyError,TypeError):
                        damaged.add(cid)
                    checked.add(cid)
                if cid not in damaged:
                    if cut is not None: item['cut_frame']=to_cut(edit,math.floor(proof['seconds']*24))
                    item.update(state=proof['result'],source=cid,take=edit['take'],at=proof['seconds'],note=proof['note'][:180])
                else: item['state']='unverified'
            else: item['state']='recheck'
        results[goal]=item
    answer=[]
    for key,item in results.items():
        downstream=uses.get(key,[])
        involved={goals[key][0] if goals.get(key) else None,item.get('source'),*(x[0] for x in downstream)}
        if focus and focus not in involved: continue
        checks=[]
        for cid,j,consumer in downstream:
            pos=f'{cid}.{j}'
            # When both are observed, order the observations, including an event
            # captured earlier or later than the intended shot.
            reaction=results.get(consumer,{})
            seen=reaction.get('state')=='shown'
            location=reaction['source'] if seen else cid
            if location not in ranks:
                if cut is not None: checks.append(dict(use=pos,why='use_outside_cut'))
                continue
            if item['state']!='shown':
                checks.append(dict(use=pos,why='not_witnessed'))
            elif ranks[location]<ranks[item['source']]:
                checks.append(dict(use=pos,why='late'))
            elif location==item['source']:
                if not seen: checks.append(dict(use=pos,why='check_order'))
                elif math.floor(item['at']*24)>=math.floor(reaction['at']*24):
                    checks.append(dict(use=pos,why='late'))
        if downstream:
            item['uses']=[f'{c}.{j}' for c,j,_ in downstream]
        if checks: item['check']=checks
        answer.append(item)
    return answer
