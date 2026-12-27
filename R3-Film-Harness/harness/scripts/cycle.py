"""Session-owned editorial barrier. Only the renderer runs while Codex waits."""
import argparse, contextlib, fcntl, io, json, os, re, secrets, sys
from pathlib import Path

import geometry
import cut, review, subprocess, time
from direct import compile_clip, get_plan, ident
from prepare import target, content, same_binding
from worker import write, load, digest, fingerprint

def folder(root):
    return root/'.direction'

def guard(root):
    if (folder(root)/'state.json').exists():
        raise ValueError('Managed film: use cycle shoot / resume / decide; review is required between batches.')

def final_check(root):
    path=folder(root)/'state.json'
    if path.is_file():
        state=load(path)
        if state['phase']!='ready' or state['due']:
            raise ValueError('Pending director decision or repair. Use a partial preview while reviewing.')

def save(root,state):
    write(folder(root)/'state.json',state)

def enable(root):
    if not (folder(root)/'state.json').exists():
        save(root,dict(phase='ready',due={},notes={},index=0))

def methods(root,film,ids):
    import evolve,casebook
    opposed={r.get('topic') for r in cut.history(root) if r.get('outcome') in ('mixed','worse')}
    checks=casebook.recall(root,film,ids)
    try:
        hits=evolve.suggestions(film,ids,opposed=opposed)
        entries=evolve.inbox([root],evolve.DEFAULT)
        return dict(check_only=checks,active=hits,unreviewed=entries[-8:],total=len(entries))
    except (OSError,ValueError,TypeError,KeyError,IndexError,OverflowError,RecursionError):
        return {'check_only':checks,'warning':'Check method registry separately. No production dependency.'}

def spec(root,film,ids,due):
    if not 1<=len(ids)<=4 or len(set(ids))!=len(ids):
        raise ValueError('Choose one to four distinct clips.')
    clips={c['id']:c for c in film['clips']}
    planned={}
    for cid in ids:
        c=clips[ident(cid)]
        plan=compile_clip(film,c)
        req=target(root,film,plan)
        if not req: raise ValueError('Sync verified images and voices before committing '+cid)
        mark=fingerprint(req)
        if cid in due and (due[cid]['old']==mark or due[cid].get('unbound')==fingerprint(plan)):
            raise ValueError('Revise/Replan did not change the actual request: '+cid)
        planned[cid]=dict(request=mark,plan=plan,spatial=geometry.risks(film,c))
    return planned

def dependencies_to_review(root,film,ids,due):
    """Expose explicit waits at preview time. Never infer a dependency from the story text."""
    from handoff import dependencies
    from events import observed
    clips=[c for c in film['clips'] if c['id'] in ids and dependencies(c)]
    if not clips: return {}
    log=cut.history(root)
    picks={x['clip']:x for x in log if x['op']=='select'}
    facts=observed(log,picks)
    result={}
    for clip in clips:
        for source in sorted(dependencies(clip)):
            required=clip.get('needs',{}).get(source,{})
            if (source in ids or source in due or source not in picks
                    or any(facts.get(source,{}).get(k)!=v for k,v in required.items())):
                result.setdefault(clip['id'],[]).append(source)
    return result

def begin(root,state,film,ids,server,gpu):
    if state['phase']!='ready': raise ValueError('Finish the open batch first.')
    if list((root/'.pending').glob('*.json')): raise ValueError('Reconcile pending SSH receipt first.')
    need={k for k,v in state['due'].items() if v['mode']=='revise'}
    if need and not need.intersection(ids): raise ValueError('Address outstanding repair first.')
    plan=spec(root,film,ids,state['due'])
    from inventory import check_choices
    for clip in film['clips']:
        if clip['id'] in plan: check_choices(root,film,clip,plan[clip['id']]['plan'])
    if server and (not (root/'.uploaded.json').exists() or load(root/'.uploaded.json')['sha']!=digest(root/'film.json')):
        raise ValueError('Run put after checking your changes.')
    selection=cut.selected(root)
    for cid in ids:
        if cid in selection and cid not in state['due']:
            raise ValueError('Locked take. Use cycle revise with a reason first: '+cid)
    for k in ids:
        for path in (root/'takes'/k).glob('*/receipt.json'):
            if fingerprint(content(load(path.parent/'request.json')))==plan[k]['request']:
                raise ValueError('Existing request: inspect the verified take before spending again '+k)
    key=secrets.token_hex(8)
    for old in ('packet','missing','status','key','review','actions','new_due','expected'):
        state.pop(old,None)
    state.update(phase='sending',server=server,gpu=gpu,token=key,index=state['index']+1,
                 planned=plan,before={k:v['take'] for k,v in selection.items() if k in ids},
                 memory=methods(root,film,ids))
    save(root,state)
    return key

def attach(root,state,key):
    if not isinstance(key,str) or not re.fullmatch(r'[0-9a-f]{16}',key): raise ValueError('Unknown submission key')
    state.update(phase='waiting',key=key)
    save(root,state)

def dispatch(root,state,film,ids,server,gpu):
    import remote,batch
    if state['phase']!='ready': raise ValueError('Finish the open batch first.')
    if not 1<=len(ids)<=4 or len(set(ids))!=len(ids): raise ValueError('Choose one to four distinct clips.')
    if not server:
        from worker import runtime
        from batch import manifest
        expected=fingerprint(manifest(root,film,ids,gpu,runtime(),True))[:16]
    token=begin(root,state,film,ids,server,gpu)
    if server:
        try:
            key=remote.main(root,'queue','--screen','--gpu',str(gpu),*ids,_cycle=token)
        except Exception:
            # remote.main writes the ticket before contacting the server.
            if not (root/'.pending'/('submission-'+token+'.json')).exists():
                state.update(phase='ready')
                save(root,state)
            raise
    else:
        state['expected']=expected
        save(root,state)
        key=batch.launch(root,film,ids,gpu,True,_cycle=token)
    attach(root,state,key)
    if server: (root/'.pending'/('submission-'+token+'.json')).unlink(missing_ok=True)

def received(root,state,row):
    if row.get('active'): return
    takes=row.get('takes',{})
    if not set(takes)<=set(state['planned']): raise ValueError('Foreign batch')
    packet={}
    for cid,take in takes.items():
        d,r=review.resolve(root,cid+'/'+take)
        expected=state['planned'][cid]
        req=content(load(d/'request.json'))
        if fingerprint(req)!=expected['request'] or not same_binding(load(d/'binding.json'),expected['plan']):
            raise ValueError('Final binding/request differs from approved input for '+cid)
        ev=d/'evidence.json'
        def healthy():
            if not all((d/f).is_file() for f in ('frames.jpg','listen.wav','evidence.json')): return False
            try: e=load(ev)
            except ValueError: return False
            return (e.get('video_sha256')==r['sha256'] and e.get('listen_sha256')==digest(d/'listen.wav'))
        if not healthy(): review.evidence(root,cid+'/'+take)
        if not healthy(): raise ValueError('Missing inspection media')
        e=load(ev)
        packet[cid]=dict(take=take,media=r['sha256'],frames=digest(d/'frames.jpg'),audio=e['listen_sha256'],
                         cuts=e.get('possible_cuts'),words=e.get('text',''),flags=row.get('checks',{}).get(cid,[]))
        if expected.get('spatial'):
            try:
                packet[cid]['geometry']=geometry.panel(d,r,expected['spatial'],e.get('possible_cuts'))
            except (OSError,KeyError,ValueError,TypeError,subprocess.SubprocessError):
                packet[cid]['geometry']=dict(shots=[s[0] for s in expected['spatial']],inspect='native.mp4')
    missing=[c for c in state['planned'] if c not in packet]
    state.update(phase='review',packet=packet,missing=missing,status=row['status'])
    save(root,state)

def wait(root,state,timeout):
    import remote,batch
    if state['phase']=='sending':
        token='submission-'+state['token']
        if state['server'] and (root/'.pending'/(token+'.json')).exists():
            state.update(phase='waiting',key=token)
        elif not state['server'] and state.get('expected') and (root/'batches'/state['expected']/'approved.json').is_file():
            attach(root,state,state['expected'])
        else: raise ValueError('Interrupted dispatch: reconcile status and use cycle attach KEY. Never resubmit blindly.')
    if state['phase']!='waiting': return
    key=state['key']
    with contextlib.redirect_stdout(io.StringIO()):
        if state['server']:
            until=time.monotonic()+timeout
            for attempt in range(4):
                try:
                    rows=remote.main(root,'collect',key,'--timeout',str(timeout))
                    break
                except subprocess.CalledProcessError as err:
                    # Reopen only a read-only ticket. Never issue another queue call.
                    if err.returncode not in (10,12,30,35,255) or attempt==3 or timeout<=0: raise
                    time.sleep(min(30,5*2**attempt))
                    timeout=max(0,int(until-time.monotonic()))
        else: rows=batch.wait(root,[key],timeout)
    received(root,state,rows[key])

def require_note(v):
    if not isinstance(v,str) or not v.strip(): raise ValueError('Specify observed evidence and decision.')
    return v.strip()

def revise(root,state,cid,note,topic):
    if state['phase']!='ready': raise ValueError('Review open batch first')
    if cid in state['due']: raise ValueError('Use the existing repair decision.')
    pick=cut.selected(root)[cid]
    d,_=review.resolve(root,cid+'/'+pick['take'],pick)
    change=dict(mode='revise',old=fingerprint(content(load(d/'request.json'))),
                topic=ident(topic),note=require_note(note),take=pick['take'])
    state['due'][cid]=change
    cut.record(root,'revise',cid,note,evidence=pick['take'],topic=topic)
    save(root,state)

def decide(root,state,film,doc):
    if state['phase']!='review': raise ValueError('No batch ready for review')
    packet=state['packet']
    if doc.get('batch')!=state['key'] or set(doc['clips'])!=set(packet):
        raise ValueError('Review this batch and every returned clip exactly once')
    if state['missing']: require_note(doc.get('recovery'))
    picks=cut.selected(root)
    due=state['due'].copy()
    actions=[]
    for cid,row in packet.items():
        choice=doc['clips'][cid]
        take=row['take']
        if choice['take']!=take: raise ValueError('Wrong take')
        key=cid+'/'+take
        d,r=review.resolve(root,key)
        if (row['media'],row['frames'],row['audio'])!=(r['sha256'],digest(d/'frames.jpg'),digest(d/'listen.wav')):
            raise ValueError('Review inputs changed.')
        text=' / '.join(require_note(choice.get(k)) for k in ('picture','sound','decision'))
        op=choice['use']
        if row.get('geometry') and op=='keep':
            report=choice.get('geometry',{})
            for shot in row['geometry']['shots']:
                item=report.get(str(shot),{}) if isinstance(report,dict) else {}
                if not isinstance(item,dict) or item.get('status') not in ('clear','minor'):
                    raise ValueError('Review body and occlusion before keeping '+cid+' shot '+str(shot))
                text+=' / geometry %s %s '%(shot,item['status'])+require_note(item.get('evidence'))
            if row['geometry'].get('sheet') and digest(d/'geometry.jpg')!=row['geometry']['sha256']:
                raise ValueError('Spatial review sheet changed, recheck native frames.')
        previous=state['before'].get(cid)
        base_take=state['due'].get(cid,{}).get('take')
        if op not in ('keep','previous','revise') or op=='previous' and not (previous or base_take):
            raise ValueError('Use keep, previous or revise')
        if picks.get(cid,{}).get('take')!=previous: raise ValueError('Selection changed during review')
        old=due.pop(cid,None)
        topic=ident(choice.get('topic') or (old or {}).get('topic') or 'continuity')
        if op=='revise':
            due[cid]=dict(mode='revise',old=state['planned'][cid]['request'],topic=topic,note=text,take=take)
        if op=='keep':
            actions.append(('select',text,cut.proposal(root,key)))
        elif op=='previous' and not previous:
            actions.append(('select',text,cut.proposal(root,cid+'/'+base_take)))
        else:
            actions.append(('revise' if op=='revise' else 'reject',text,dict(clip=cid,evidence=take)))
        prior=(old or {}).get('take') or previous
        if prior:
            from prepare import delta
            before,a=review.resolve(root,cid+'/'+prior)
            outcome=choice['outcome']
            if outcome not in ('better','mixed','worse') or a['sha256']==row['media']:
                raise ValueError('Compare distinct native takes, including negative results.')
            if outcome=='better' and op!='keep': raise ValueError('Only retained improvements count as better')
            if outcome=='worse' and op=='keep': raise ValueError('Do not replace a good take with a worse one')
            pair=[dict(take=prior,sha256=a['sha256']),dict(take=take,sha256=row['media'])]
            actions.append(('remember',text,dict(clip=cid,topic=topic,evidence=pair,outcome=outcome,
                                           changes=delta(before,content(load(d/'request.json'))))))
        else:
            actions.append(('remember',text,dict(clip=cid,evidence=[dict(take=take,sha256=row['media'])])))
    reason=require_note(doc['next'])
    following=doc['replan']
    if not isinstance(following,dict): raise ValueError('Use a map of future clip IDs to reasons')
    if not set(doc.get('baselines',{}))<=set(following): raise ValueError('Unexpected replan baseline')
    for cid,note in following.items():
        if cid in picks or cid in packet or cid in due: raise ValueError('Replan only uncommitted footage')
        clip=next((c for c in film['clips'] if c['id']==cid),None)
        if not clip: raise ValueError('Unknown future clip')
        plan=compile_clip(film,clip)
        req=target(root,film,plan)
        due[cid]=dict(mode='replan',old=fingerprint(req) if req else None,
                      unbound=None if req else fingerprint(plan),note=require_note(note))
        if cid in doc.get('baselines',{}):
            base=ident(doc['baselines'][cid])
            d,_=review.resolve(root,cid+'/'+base)
            if fingerprint(content(load(d/'request.json')))!=due[cid]['old']: raise ValueError('Stale replan baseline')
            due[cid].update(take=base)
        actions.append(('replan',note,dict(clip=cid,evidence=state['key'])))
    actions.append(('checkpoint',reason,dict(clip=next(iter(state['planned'])),evidence=state['key'])))
    state.update(phase='committing',review=doc,actions=actions,new_due=due)
    save(root,state)
    commit(root,state,film)

def commit(root,state,film):
    # Resume an interrupted journal append without duplicating a decision.
    known={x.get('decision_id') for x in cut.history(root)}
    for i,(op,note,fields) in enumerate(state['actions']):
        uid=state['token']+'-'+str(i)
        if uid not in known: cut.record(root,op,note=note,decision_id=uid,**fields)
    trail=folder(root)/('review-%04d.json'%state['index'])
    write(trail,state)
    save(root,dict(phase='ready',index=state['index'],due=state['new_due'],
                   notes=state['review']['next'],last=trail.name))

def summary(root,state,film):
    result={k:state[k] for k in ('index','phase','key','missing','notes','due','packet') if k in state}
    chosen=cut.selected(root)
    config=folder(root)/'family.json'
    if state['phase']=='ready' and config.exists():
        try:
            import casebook
            result['checks_indexed']=len(casebook.sync(root,load(config)['family']))
        except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError) as exc:
            result['check_pending']=type(exc).__name__+': retry casebook sync separately; shooting remains available.'
        if (root/'post').is_dir():
            from transfer import recover
            recovery=recover(root)
            if recovery: result['diagnostic_recovery']=recovery
    if state.get('memory'): result['review_checks']=state['memory'].get('check_only',[])
    result['RSI']=methods(root,film,[c['id'] for c in film['clips'] if c['id'] not in chosen or c['id'] in state['due']])
    print(json.dumps(result,ensure_ascii=False,separators=(',',':')))

def main(root,*args):
    p=argparse.ArgumentParser(prog='film.py PROJECT cycle')
    sp=p.add_subparsers(dest='op',required=True)
    sp.add_parser('status')
    sp.add_parser('family').add_argument('family')
    for op in ('shoot','resume','attach','preview'):
        s=sp.add_parser(op)
        if op in ('shoot','preview'):
            s.add_argument('ids',nargs='+')
        if op=='shoot':
            s.add_argument('--remote',action='store_true')
            s.add_argument('--gpu',type=int,required=True)
        if op=='attach': s.add_argument('key')
        s.add_argument('--timeout',type=int,default=14400)
    s=sp.add_parser('retain')
    s.add_argument('cid')
    s.add_argument('reason')
    s=sp.add_parser('revise')
    s.add_argument('cid')
    s.add_argument('topic')
    s.add_argument('reason')
    s=sp.add_parser('decide')
    s.add_argument('file',type=Path)
    a=p.parse_args(args)
    if not 0<=getattr(a,'timeout',0)<=86400: raise ValueError('Invalid wait')
    film=get_plan(root)
    folder(root).mkdir(exist_ok=True)
    with (folder(root)/'lock').open('a') as f:
        if a.op!='status':
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        elif not (folder(root)/'state.json').exists():
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        enable(root)
        path=folder(root)/'state.json'
        state=load(path)
        if a.op=='family':
            cfg=folder(root)/'family.json'
            if cfg.exists() and load(cfg)['family']!=a.family: raise ValueError('Keep one family for all adaptations')
            write(cfg,dict(family=ident(a.family)))
        if a.op=='retain':
            if state['phase']!='ready' or a.cid not in state['due']: raise ValueError('No pending change for this clip')
            pick=cut.selected(root).get(a.cid)
            if not pick: raise ValueError('No retained take')
            review.resolve(root,a.cid+'/'+pick['take'],pick)
            cut.record(root,'retain',a.cid,require_note(a.reason),evidence=pick['take'])
            del state['due'][a.cid]
            save(root,state)
        if a.op=='preview':
            planned=spec(root,film,a.ids,state['due'])
            print(json.dumps(dict(requests={k:v['request'][:16] for k,v in planned.items()},
                                  review_first=dependencies_to_review(root,film,a.ids,state['due']),
                                  family_registered=(folder(root)/'family.json').is_file(),
                                  RSI=methods(root,film,a.ids)),ensure_ascii=False))
            return
        if a.op=='revise': revise(root,state,a.cid,a.reason,a.topic)
        if a.op=='decide': decide(root,state,film,load(a.file))
        if a.op=='shoot':
            if a.gpu<0: raise ValueError('Choose a GPU')
            dispatch(root,state,film,a.ids,a.remote,a.gpu)
        if a.op=='attach':
            if state['phase']!='sending': raise ValueError('Only attach interrupted submissions')
            attach(root,state,a.key)
        if a.op in ('resume','shoot','attach'):
            if state['phase']=='committing': commit(root,state,film)
            else: wait(root,state,a.timeout)
        summary(root,load(path),film)
