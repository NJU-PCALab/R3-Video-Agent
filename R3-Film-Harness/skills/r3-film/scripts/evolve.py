#!/usr/bin/env python3
"""Review cross-film methods separately. Never edit, submit or select a film."""
import argparse
from collections import namedtuple
import datetime
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata

from cut import history
from coverage_map import Coverage
from direct import TAG, compile_clip, get_plan, ident
from prepare import content, delta, target, same_binding
from review import resolve
from worker import fingerprint, load


# Only this reviewed vocabulary can reach a director. A wording change gets a new ID.
CHECKS = {
    'setting': 'Background disappears in the reverse? Reuse the established location in the affected cut. Verify light, acting and geography.',
    'sound': 'Hearing spoken directions? Test a summary with visible nouns only. Listen for leaks and missing dialogue.',
    'staging': 'Prop stuck to a character? Test an empty-handed cast portrait. Check the prop state separately across the cut.',
    'timing': 'Exchange clipped? Test moving only the cut so the response ends in view. Check both voices and the next entrance.',
    'framing': 'Blocking drifts? Test one composition frame in the last image slot. Check screen sides, motion and identities.',
}
SPEECH = ('silent','solo','exchange')
LIMIT = 1024 * 1024
DEFAULT = Path.home()/'.config/r3-film/methods.json'
Take = namedtuple('Take','folder media binding request')


class ReviewError(ValueError):
    """Only fixed operator guidance is safe to echo from an imported film."""


def require(ok, why):
    if not ok: raise ReviewError(why)


def speech(lines):
    return SPEECH[min(2,len({line[1] for line in lines}))]


def method_id(topic,action,voices):
    return fingerprint([1,topic,action,voices,CHECKS[action]])[:16]


def applicable(action,film,clip,plan):
    if action=='setting':
        rows=plan.get('coverage') or []
        return bool(rows and any(film['assets'][k]['kind']=='set' and any(k not in r['refs'] for r in rows[1:])
                                 for k in rows[0]['refs']))
    if action=='sound': return 'coverage' not in plan and bool(clip.get('setup'))
    if action=='timing': return len(clip['shots'])>1 and speech(plan['dialogue'])=='exchange'
    if action=='staging': return any(film['assets'][k]['kind']=='cast' for k in plan['images'])
    if action=='framing' and len(plan['images'])<9:
        # Appending a picture here must not shift any existing reference index.
        seen=set()
        for row in plan.get('coverage',[]):
            for ids in row['refs'].values(): seen.update(ids)
            if 'frame' in row: seen.add(row['frame']['image'])
            elif len(seen)==len(plan['images']): return True
    return False


def normalized(text):
    key=''.join(x for x in unicodedata.normalize('NFKC',text).casefold() if x.isalnum())
    require(key,'Provide a title, story beats and a stable family ID')
    return fingerprint(key)


def identity(root,film,family):
    # Seed, paths, local IDs and title edits cannot turn the same beats into a new story.
    script=[TAG.sub('role',s['view'])+' '.join(line[1] for line in s.get('lines',[]))
            for c in film['clips'] for s in c['shots']]
    return dict(family=normalized(ident(family)),title=normalized(film['title']),
                story=normalized(' '.join(c['beat'] for c in film['clips'])),
                script=normalized(' '.join(script)),project=fingerprint(str(root)))


def tokens(row):
    return set(row['identity'].values()) | set(row['media']) | set(row['inputs'])


def unchanged_plan(root,film,clip,folder,plan):
    # Review-only annotations can change independently of the verified H3 input.
    current=compile_clip(film,clip)
    return same_binding(plan,current) and not delta(folder,target(root,film,current))


def recorded_coverage(film,plan):
    coverage=Coverage(film['assets'])
    for i,row in enumerate(plan.get('coverage',[]),1):
        if row['shot']!=i or coverage.map(row,row['refs'],i)!=row: return None
    if list(coverage.images)==plan['images']: return coverage


def portrait_labels(film,old,new,before,after):
    """Verify each take's own portrait label, independent of later board edits."""
    if 'coverage' not in old or 'coverage' not in new or before==after: return False
    if len(old['coverage'])!=len(new['coverage']): return False
    for a,b in zip(old['coverage'],new['coverage']):
        refs={k:[after if x==before else x for x in ids] for k,ids in a['refs'].items()}
        if dict(a,refs=refs)!=b: return False
    owner=film['assets'][before].get('of',before)
    prompts=[]
    for plan in (old,new):
        coverage=recorded_coverage(film,plan)
        if not coverage or owner not in coverage.by_subject: return False
        label=f'<Subject {list(coverage.by_subject).index(owner)+1}>'
        expected=coverage.describe(owner,label)
        definitions,sep,rest=plan['prompt'].partition('\n\nsummary:\n')
        lines=definitions.split('\n')
        if not sep or lines[0]!='subject_definitions:': return False
        if [line for line in lines if line.startswith(label)]!=[expected]: return False
        lines[lines.index(expected)]=label
        prompts.append((lines,rest))
    return prompts[0]==prompts[1]


def composition_frame(film,old,new,a,b):
    """Undo one appended PE frame on the saved requests, including its three exact cues."""
    n=len(old['images'])
    if not 1<=n<9 or len(new['images'])!=n+1 or old['images']!=new['images'][:-1]: return False
    if old['voices']!=new['voices'] or len(a['conditions'])!=n+len(old['voices']): return False
    if len(b['conditions'])!=len(a['conditions'])+1: return False
    inputs=b['conditions'][:]
    added=inputs.pop(n)
    if added['type']!='image' or inputs!=a['conditions'] or not re.fullmatch('[0-9a-f]{64}',added['sha256']): return False
    if any(c['sha256']==added['sha256'] for c in inputs): return False
    rows=new.get('coverage',[])
    if not rows or len(rows)!=len(old.get('coverage',[])): return False
    changes=[(x,y) for x,y in zip(old['coverage'],rows) if x!=y]
    if len(changes)!=1: return False
    before,row=changes[0]
    key=new['images'][-1]
    if 'frame' in before or dict(before,frame=dict(image=key,use='composition'))!=row: return False
    coverage=recorded_coverage(film,new)
    if not coverage or not recorded_coverage(film,old): return False
    defs,retain=[],[]
    coverage.anchor_text(defs,retain)
    offset=len(coverage.by_subject)+len(defs)
    blocks=[s.split('\n') for s in new['prompt'].split('\n\n')]
    if len(blocks)!=6 or new['prompt'].count(coverage.images[key])!=3: return False
    for block,header,line in ((blocks[0],'subject_definitions:',defs[-1]),(blocks[2],'retention_analysis:',retain[-1])):
        if block[0]!=header or len(block)<=offset or block.pop(offset)!=line: return False
    shot=row['shot']+1
    cue=' '+coverage.cues(row)
    details=blocks[3]
    if details[0]!='detailed_description:' or len(details)<=shot: return False
    if not details[shot].startswith(f"[Shot {row['shot']}] ") or details[shot].count(cue)!=1: return False
    details[shot]=details[shot].replace(cue,'')
    return '\n\n'.join('\n'.join(block) for block in blocks)==old['prompt']


def set_return(film,old,new,before,after):
    """Restore an existing location in later cuts only; reject broader rewrites."""
    if not all(k in old and k in new for k in ('coverage','images')): return False
    if old['images']!=new['images'] or not recorded_coverage(film,old) or not recorded_coverage(film,new): return False
    if len(old['coverage'])!=len(new['coverage']): return False
    places={k for k in old['coverage'][0]['refs'] if film['assets'][k]['kind']=='set'}
    if len(places)!=1: return False
    place=places.pop()
    additions=set()
    for x,y in zip(old['coverage'],new['coverage']):
        if x==y: continue
        if place in x['refs'] or {**x,'refs':{**x['refs'],place:old['coverage'][0]['refs'][place]}}!=y:
            return False
        additions.add(x['shot'])
    if not additions: return False
    sub='<Subject %s>'%(list(old['coverage'][0]['refs']).index(place)+1)
    lines=before['prompt'].splitlines()
    other=after['prompt'].splitlines()
    if len(lines)!=len(other): return False
    changed=set()
    for a,b in zip(lines,other):
        if a==b: continue
        if a.startswith(sub+' (appears in ') and b.startswith(sub+' (appears in '):
            if a.partition('):')[2]!=b.partition('):')[2]: return False
            continue
        m=re.match(r'^\[Shot (\d+)\] At (\S+), hard cut to [^.]+\. ',a)
        if not m or not b.startswith(m[0]): return False
        tail=a[m.end():]
        if not tail or not b.endswith(tail): return False
        extra=b[m.end():-len(tail)]
        if extra.count(sub)!=1 or not re.fullmatch(r"[A-Za-z ,'-]{2,120}",extra.replace(sub,'')): return False
        changed.add(int(m[1]))
    return changed==additions


def matches(action,film,plans,requests,changes):
    a,b=requests
    old,new=plans
    if old['dialogue']!=new['dialogue']: return False
    if action=='framing':
        return changes==['conditions','prompt'] and composition_frame(film,old,new,a,b)
    if action=='staging':
        if changes not in (['conditions'],['conditions','prompt']): return False
        if len(a['conditions'])!=len(b['conditions']): return False
        changed=[i for i,pair in enumerate(zip(a['conditions'],b['conditions'])) if pair[0]!=pair[1]]
        if len(changed)!=1: return False
        i=changed[0]
        images=old['images'][:]
        if i>=len(images) or len(images)!=len(new['images']): return False
        before,after=images[i],new['images'][i]
        images[i]=after
        assets=film['assets']
        return (images==new['images'] and assets[before]['kind']==assets[after]['kind']=='cast' and
                assets[before].get('of',before)==assets[after].get('of',after) and
                all(req['conditions'][i]['type']=='image' for req in requests) and
                a['conditions'][i]['sha256']!=b['conditions'][i]['sha256'] and
                ('prompt' not in changes or portrait_labels(film,old,new,before,after)))
    if old['images']!=new['images'] or changes!=['prompt']: return False
    if action=='timing':
        mask=r'(?m)^(\[Shot \d+\] At 00:)\d\d\.\d{3}(?=, hard cut to )'
        return (speech(new['dialogue'])=='exchange' and
                re.sub(mask,r'\1',a['prompt'])==re.sub(mask,r'\1',b['prompt']))
    if action=='setting': return set_return(film,old,new,a,b)
    if action!='sound': return False
    def split(prompt):
        start,rest=prompt.split('\n\nsummary:\n',1)
        return start,rest.split('\n\nretention_analysis:\n',1)[1]
    return split(a['prompt'])==split(b['prompt'])


def sample(root,cid,take):
    folder,info=resolve(root,cid+'/'+ident(take))
    binding=load(folder/'binding.json')
    request=content(load(folder/'request.json'))
    require(binding['id']==cid and request['task']=='ref2va','Check clip and renderer')
    for key,sha in binding.get('pins',{}).items():
        require(request['conditions'][binding['images'].index(key)]['sha256']==sha,'Check inspected image pins')
    return Take(folder,info['sha256'],binding,request)


def witness(who,cid,samples):
    # Also reject a rerender of the same requests with a new seed or different URIs.
    return dict(identity=who,clip=fingerprint(cid),media=[s.media for s in samples],
                inputs=[fingerprint(dict(s.request,seed=None)) for s in samples])


def evidence(root,film,family,topic,action):
    who=identity(root,film,family)
    journal=history(root)
    picks={e['clip']:e for e in journal if e['op']=='select'}
    clips={c['id']:c for c in film['clips']}
    for index,e in enumerate(journal):
        if e['op']!='remember' or e.get('topic')!=topic or 'outcome' not in e: continue
        cid=ident(e['clip'])
        before,after=e['evidence']
        pair=[sample(root,cid,r['take']) for r in (before,after)]
        a,b=pair
        require(a.media!=b.media and [a.media,b.media]==[before['sha256'],after['sha256']],'Check both native hashes')
        changes=delta(a.folder,b.request)
        require(e['changes']==changes,'Check lesson request deltas')
        if not matches(action,film,[a.binding,b.binding],[a.request,b.request],changes): continue
        result=e['outcome']
        require(result in ('better','mixed','worse'),'Check lesson outcome')
        item=dict(witness(who,cid,pair),topic=fingerprint(topic),action=action,voices=speech(b.binding['dialogue']),
                  outcome=result,lesson=fingerprint(e))
        if result=='better':
            pick=picks.get(cid,{})
            if not (pick.get('take')==b.folder.name and pick.get('sha256')==b.media and
                    pick.get('plan')==fingerprint(b.binding) and cid in clips and
                    unchanged_plan(root,film,clips[cid],b.folder,b.binding)): continue
            item['selection']=fingerprint(pick)
        yield item,index,journal,b.folder.parent


def replay(events):
    """Derive admission from the chronological log. Ignore stored status claims."""
    states={}
    seen=set()
    for event in events:
        key=event['method']
        op=event['op']
        require(event['by'] in ('human','codex'),'Missing review')
        if op in ('record','validate'):
            action,voices,topic=event['action'],event['voices'],event['topic']
            require(voices in SPEECH and re.fullmatch('[0-9a-f]{64}',topic) and
                    key==method_id(topic,action,voices),'Unknown method revision')
            states.setdefault(key,dict(action=action,voices=voices,topic=topic,status='collecting',
                                       films=0,used=set(),trial=None))
        state=states[key]
        stage=state['status']
        if op in ('record','validate'):
            ids=tokens(event)
            if op=='validate':
                require(not {event['media'][1],event['inputs'][1]} & seen,'Holdout reuses a known result')
            seen.update(ids)
            if stage in ('retired','suspended','blocked'): continue
            if event['outcome'] in ('mixed','worse'):
                state['status']='suspended' if stage=='active' else 'blocked'
                continue
            require(event['outcome']=='better' and event['selection'],'Missing selection')
            if op=='validate':
                trial=state['trial']
                require(stage=='trial' and trial['identity']==event['identity'] and trial['clip']==event['clip']
                        and trial['media']==event['media'][:1] and trial['inputs']==event['inputs'][:1]
                        and not ids & state['used'],'Unmatched trial')
                state.update(status='validated',films=state['films']+1)
            elif stage=='collecting' and not ids & state['used']:
                state['films']+=1
            state['used'].update(ids)
        elif op=='propose':
            require(stage=='collecting' and state['films']>=2,'Need two independent locked improvements')
            state['status']='proposed'
        elif op=='trial':
            require(stage=='proposed' and not tokens(event) & seen,'Reserve an unseen story after proposal')
            seen.update(tokens(event))
            state.update(status='trial',trial=event)
        elif op=='adopt':
            require(stage=='validated','Validate on the reserved film before adopting')
            state['status']='active'
        elif op=='rollback':
            require(stage!='retired','Already retired')
            state['status']='retired'
        else:
            raise ValueError('Invalid operation')
    return states


def reserve(root,film,family,cid,state):
    clip=next((c for c in film['clips'] if c['id']==cid),None)
    require(clip and state['topic'] in {fingerprint(t) for t in clip.get('topics',[])},'Match the exact topic')
    takes=[t for t in (root/'takes'/cid).iterdir() if t.is_dir()]
    require(len(takes)==1,'Reserve before trying a second take')
    baseline=sample(root,cid,takes[0].name)
    require(applicable(state['action'],film,clip,baseline.binding),'Method does not apply to the baseline')
    require(speech(baseline.binding['dialogue'])==state['voices'] and
            unchanged_plan(root,film,clip,baseline.folder,baseline.binding),'Need one matching untouched baseline')
    log=history(root)
    require(not any(e['op']=='remember' and fingerprint(e.get('topic'))==state['topic'] for e in log),
            'Use an untested title')
    return dict(witness(identity(root,film,family),cid,[baseline]),prefix=fingerprint(log),size=len(log))


def update(events,args):
    states=replay(events)
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    def append(op,key,**data):
        events.append(dict(op=op,method=key,by=args.reviewed_by,at=now,**data))
    if args.cmd in ('trial','record'):
        root=args.project.resolve()
        film=get_plan(root)
    if args.cmd=='record':
        items=list(evidence(root,film,args.family,ident(args.topic),args.action))
        require(items,'Need a matching verified lesson and a current selection for better')
        prior={e.get('lesson') for e in events}
        # A losing test must still reach review if a later retry was selected.
        opposed={r['voices'] for r,_,_,_ in items if r['outcome']!='better'}
        for item,i,log,folder in items:
            key=method_id(item['topic'],item['action'],item['voices'])
            if item['lesson'] in prior: continue
            op='record'
            state=states.get(key,{})
            if state.get('status')=='trial' and item['voices'] not in opposed:
                trial=state['trial']
                if tokens(item) & tokens(trial):
                    require(i>=trial['size'] and fingerprint(log[:trial['size']])==trial['prefix'] and
                            sum(t.is_dir() for t in folder.iterdir())==2 and trial['at']<log[i]['at']<=now,
                            'Use the first prospective test of the reserved clip')
                    op='validate'
                    state['status']='validating'
            append(op,key,**item)
            prior.add(item['lesson'])
    elif args.cmd=='trial':
        append('trial',args.method,**reserve(root,film,args.family,ident(args.clip),states[args.method]))
    else:
        append(args.cmd,args.method)
    return replay(events)


def read(path):
    if not path.parent.exists(): return []
    parent=path.parent.lstat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.getuid() and
            not parent.st_mode & 0o022,'Use a trusted private directory')
    try: fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError: return []
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1 and
                not info.st_mode & 0o077 and info.st_size<=LIMIT,'Use a private regular registry up to 1 MiB')
        data=json.loads(stream.read(LIMIT+1))
    events=data['events']
    require(data['schema']==1 and isinstance(events,list) and data['checksum']==fingerprint(events),
            'Registry damaged, restore a reviewed backup')
    return events


def save(path,events):
    raw=json.dumps(dict(schema=1,events=events,checksum=fingerprint(events)),separators=(',',':')).encode()
    require(len(raw)<=LIMIT,'Registry full, archive before continuing')
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        tmp=Path(out.name)
        try:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def suggestions(film,scope,registry=None,*,opposed=()):
    """Optional read-only lookup. No source project access, intervention or approval."""
    try:
        wanted=set(scope)
        clips=[c for c in film['clips'] if c['id'] in wanted and c.get('topics')]
        if not clips: return []
        states=replay(read(DEFAULT if registry is None else Path(registry)))
        active={k for k,s in states.items() if s['status']=='active'}
        if not active: return []
        hits={}
        for c in clips:
            plan=compile_clip(film,c)
            voices=speech(plan['dialogue'])
            for topic in c['topics']:
                if topic in opposed: continue
                digest=fingerprint(ident(topic))
                for action,check in CHECKS.items():
                    key=method_id(digest,action,voices)
                    if key in active and applicable(action,film,c,plan):
                        hits[key]=dict(method=key,action=action,check=check)
                        if len(hits)==2: return list(hits.values())
        return list(hits.values())
    except (OSError,ValueError,KeyError,IndexError,AttributeError,TypeError,RecursionError,OverflowError):
        return []


def inbox(projects,registry):
    """Discover reviewable pairs on an explicit film list. Never register them here."""
    known={item['lesson'] for item in read(registry) if 'lesson' in item}
    pending=[]
    for idx,folder in enumerate(projects,1):
        root=folder.resolve()
        try:
            film=get_plan(root)
            journal=history(root)
            discovered={}
            for i,item in enumerate(journal):
                if item['op']!='remember' or not item.get('topic') or 'outcome' not in item: continue
                topic=ident(item['topic'])
                prior=fingerprint(item) in known
                if prior: continue
                changes=item.get('changes')
                actions={('prompt',):['timing','sound','setting'],('conditions',):['staging'],
                         ('conditions','prompt'):['staging','framing']}.get(tuple(changes or []),[])
                key=(idx,topic)
                row=dict(project=idx,clip=ident(item['clip']),topic=topic,outcome=item['outcome'],
                         entry=i+1,review='local_only')
                pending.append(row)
                discovered.setdefault(key,[]).append((row,actions))
            for (_,topic),group in discovered.items():
                possible={action for _,actions in group for action in actions}
                for action in sorted(possible):
                    for e,i,_,_ in evidence(root,film,'unassigned',topic,action):
                        for row,names in group:
                            if row['entry']==i+1 and action in names:
                                row.update(review=action,voices=e['voices'])
        except (OSError,ValueError,KeyError,IndexError,AttributeError,TypeError,RecursionError,OverflowError):
            pending[:]=[row for row in pending if row['project']!=idx]
            pending.append(dict(project=idx,review='check_receipts'))
    return sorted(pending,key=lambda item:item.get('outcome')=='better')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry',type=Path,default=DEFAULT,help='private file outside films')
    commands=parser.add_subparsers(dest='cmd',required=True)
    commands.add_parser('inbox').add_argument('projects',type=Path,nargs='+')
    for cmd in ('record','propose','trial','adopt','rollback','list','history'):
        p=commands.add_parser(cmd)
        if cmd not in ('record','list'): p.add_argument('method')
        if cmd in ('trial','record'):
            p.add_argument('project',type=Path)
            p.add_argument('--family',required=True,help='stable ID shared by all versions of the story')
            if cmd=='trial': p.add_argument('clip')
            else:
                p.add_argument('topic')
                p.add_argument('action',choices=CHECKS)
        if cmd not in ('history','list'):
            p.add_argument('--reviewed-by',choices=['human','codex'],required=True)
    args=parser.parse_args()
    path=args.registry
    if args.cmd=='inbox':
        print(json.dumps(inbox(args.projects,path)))
        return
    if args.cmd in ('trial','record'):
        require(not path.resolve().is_relative_to(args.project.resolve()),'Keep the registry outside films')
    if args.cmd in ('history','list'):
        events=read(path)
        states=replay(events)
    else:
        import fcntl
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        read(path)
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            events=read(path)
            size=len(events)
            states=update(events,args)
            if len(events)>size: save(path,events)
        finally:
            os.close(fd)
    if args.cmd=='history':
        require(args.method in states,'Unknown method')
        print(json.dumps([r for r in events if r['method']==args.method],indent=2))
    else:
        print(json.dumps([dict(method=k,topic_hash=s['topic'][:12],action=s['action'],voices=s['voices'],status=s['status'],
                               films=s['films'],check=CHECKS[s['action']]) for k,s in states.items()]))


def cli():
    try:
        main()
    except (OSError,ValueError,KeyError,IndexError,AttributeError,TypeError,RecursionError,OverflowError) as exc:
        sys.exit('R³ methods: '+(str(exc) if isinstance(exc,ReviewError) else 'Check registry, method ID and verified film inputs'))


if __name__=='__main__':
    cli()
