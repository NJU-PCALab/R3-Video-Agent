"""Inspect final reference-bound requests and compare to a verified take."""
from pathlib import Path
import difflib,json
from direct import compile_clip,bind,ident
from worker import load,write,fingerprint

def comparison(root,plan,req,choice,against=None):
    """Prefer a verified matching input, never infer chronology from replicated files."""
    from review import resolve
    cid=plan['id']
    matches=[]
    candidates={}
    skipped=[]
    intended=content(req)
    for path in sorted((root/'takes'/cid).glob('*/request.json')):
        folder=path.parent
        name=folder.name
        try:
            selected=bool(choice and choice.get('take')==name)
            resolve(root,cid+'/'+name,choice if selected else None)
            binding=load(folder/'binding.json')
            change=delta(folder,intended)
            if 'unverified_request' in change: raise ValueError('Unverified request')
            if not same_binding(binding,plan) and not change: change=['binding']
            if not change: matches.append(name)
            candidates[name]=(load(path),change)
        except (ValueError,KeyError,TypeError,AttributeError,OSError):
            skipped.append(name)
    picked=choice.get('take') if choice else None
    if against:
        name=ident(against)
        if name not in candidates: raise ValueError('Choose a verified take for --against')
    elif matches:
        name=picked if picked in matches else matches[0]
    elif picked in candidates: name=picked
    elif len(candidates)==1: name=next(iter(candidates))
    else: name=None
    info=dict(matching=matches,baseline=name,unverified=skipped)
    if name is None:
        if candidates: info['choose_baseline']=list(candidates)
        return info,''
    old,fields=candidates[name]
    def lines(record):
        return record['prompt'].splitlines()+['seed='+str(record['seed']),str(record['target'])]+[
            a['type']+' '+a['sha256'] for a in record['conditions']]
    info.update(changed=fields)
    diff='\n'.join(difflib.unified_diff(lines(old),lines(req),fromfile='sent/'+name,tofile='now',lineterm=''))
    return info,diff


def prepare(root,film,clips,against=None,show_diff=False):
    from cut import selected
    if against is not None and len(clips)!=1: raise ValueError('Use --against with one clip')
    choices=selected(root)
    for clip in clips:
        p=compile_clip(film,clip)
        req=bind(root,film,p)
        folder=root/'prepared'/p['id']/fingerprint(req)[:16]
        info,diff=comparison(root,p,req,choices.get(p['id']),against)
        write(folder/'request.json',req)
        write(folder/'binding.json',p)
        write(folder/'comparison.json',info)
        (folder/'comparison.diff').write_text(diff,encoding='utf-8')
        print(p['id'],'bound',len(req['conditions']),'files, request',fingerprint(req)[:16],
              json.dumps(info,separators=(',',':')))
        if diff and show_diff: print(diff)


def status(root,film):
    from cut import selected
    from worker import image_dir
    choices=selected(root)
    cache={}
    for c in film['clips']:
        plan=compile_clip(film,c)
        intended=target(root,film,plan,cache)
        state=[]
        for k in plan['images']:
            if not (image_dir(root,k,film['assets'][k],film['assets'])/'receipt.json').is_file():state.append('missing image '+k)
        for k in plan['voices'].values():
            if not (root/'voices'/k/'receipt.json').is_file():state.append('missing voice '+k)
        for d in sorted((root/'takes'/plan['id']).glob('*')):
            if not d.is_dir():continue
            receipt=d/'receipt.json'
            st=d/'worker_status.json'
            value='unconfirmed'
            try:
                if receipt.exists():
                    from review import resolve
                    ref=choices.get(plan['id'],{})
                    _,info=resolve(root,plan['id']+'/'+d.name,ref if ref.get('take')==d.name else None)
                    value='saved' if same_binding(load(d/'binding.json'),plan) and not delta(d,intended) else 'earlier plan'
                    chosen=choices.get(plan['id'],{})
                    if chosen.get('take')==d.name:
                        value=value+' selected' if chosen.get('sha256')==info['sha256'] else 'unconfirmed'
                elif st.is_file():
                    r=load(st)
                    value='last status '+str(r.get('stage',r.get('status',r.get('state','unknown'))))
            except (KeyError,OSError,TypeError,ValueError,AttributeError): value='unconfirmed'
            state.append(d.name+' '+value)
        print(plan['id'],', '.join(state) or 'planned')


def content(request):
    """Compare across machines. Never relax the raw receipt or batch checks."""
    return dict(request, conditions=[{k:v for k,v in c.items() if k!='uri'}
                                    for c in request['conditions']])


def target(root, film, plan, cache=None):
    try:
        return content(bind(root,film,plan,display_cache=cache))
    except (ValueError, OSError, KeyError):
        return None


def delta(folder, intended):
    """Empty means both the request receipt and the content match."""
    if intended is None:
        return ['references_unavailable']
    try:
        old=load(folder/'request.json')
        if fingerprint(old)!=load(folder/'receipt.json')['request_sha256']:
            return ['unverified_request']
        previous=content(old)
        return sorted(k for k in previous.keys()|intended.keys() if previous.get(k)!=intended.get(k))
    except (ValueError, OSError, KeyError):
        return ['unverified_request']


def same_binding(actual,planned):
    # Editorial notes and audit pins can be added after the shoot. Verify the
    # actual bytes separately with delta, and preserve ownership and slot IDs.
    fields=('id','seed','seconds','images','voices','dialogue','prompt')
    return all(k in actual and actual[k]==planned.get(k) for k in fields)
