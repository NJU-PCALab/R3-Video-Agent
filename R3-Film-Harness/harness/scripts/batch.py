"""Finite, immutable shoot lists. The only detached work is media processing."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from direct import ident
from worker import digest, fingerprint, load, runtime, write

EVIDENCE = ('frames.jpg','listen.wav','evidence.json')


def acquire(stream):
    import fcntl
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def snapshot(job, recover=False):
    # Read under the lock when inactive. A crashed child cannot leave us waiting forever.
    path=job/'active.lock'
    with (path.open('rb') if path.exists() else nullcontext()) as lock:
        active = lock is not None and not acquire(lock)
        state = load(job / 'state.json')
        if not active and state['status'] not in ('finished', 'needs review'):
            state['status']='interrupted'
        if recover and not active and state['status'] in ('interrupted','needs review'):
            # Never create a receipt or infer a retry from a dead process.
            try:
                reconcile(job,state)
            except (KeyError,ValueError,OSError,TypeError,AttributeError) as exc:
                state['reconcile_error']=type(exc).__name__
        return active,state


def list_jobs(root):
    for file in sorted((root / 'batches').glob('*/state.json')):
        active,state=snapshot(file.parent)
        print('batch', file.parent.name, 'active' if active else 'inactive',
              'last state:', state['status'], 'verified:', state.get('saved', []),
              'failed:', state.get('failed', []))


def approval(job):
    spec=load(job/'approved.json')
    if fingerprint(spec)[:16]!=job.name:
        raise ValueError('The queued plan changed')
    ids=[ident(c['id']) for c in spec['film']['clips']]
    if not ids or len(set(ids))!=len(ids) or set(ids)!=set(spec['expected']):
        raise ValueError('Invalid approved clip list')
    if 'bindings' in spec and set(spec['bindings'])!=set(ids):
        raise ValueError('Incomplete original binding commitments')
    return spec,ids


def _matches_approval(spec,clip,checksum,binding):
    # Bind playback to the inputs at submission. New approvals never need the
    # current prompt compiler to reconstruct a previously rendered shot.
    from direct import compile_clip
    from prepare import same_binding
    if 'bindings' in spec:
        return spec['bindings'][clip['id']]==fingerprint([checksum,binding])
    if same_binding(binding,compile_clip(spec['film'],clip)):
        return True
    # Historical approvals serialized the visual summary as intent. Replay this
    # convention only for *reading* exact completed evidence. Never send it.
    if 'setup' not in clip and clip.get('intent') and not clip.get('pe') and not spec['film'].get('pe'):
        old=compile_clip(spec['film'],dict(clip,setup=clip['intent']))
        return same_binding(binding,old)
    return False


def take_proof(job,spec,clip,take):
    cid=clip['id']
    if spec['expected'][cid][:16]!=take:
        raise ValueError('Take outside approved batch')
    folder=job.parents[1]/'takes'/ident(cid)/ident(take)
    receipt=load(folder/'receipt.json')
    binding=load(folder/'binding.json')
    request=load(folder/'request.json')
    checksum=fingerprint(request)
    if (not _matches_approval(spec,clip,checksum,binding) or binding['prompt']!=request.get('prompt') or
            binding['seed']!=request.get('seed') or binding['seconds']!=request.get('target',{}).get('duration_seconds') or
            receipt['request_sha256']!=checksum or spec.get('requests',{}).get(cid,checksum)!=checksum):
        raise ValueError('Clip binding or request differs from the approved batch')
    return fingerprint([receipt,binding])


def reconcile(job,state):
    """Read only. A worker can commit its receipt just before the batch dies."""
    from review import resolve
    spec,ids=approval(job)
    known=state.get('takes',{})
    if set(known)!=set(state.get('saved',[])) or not set(known)<=set(ids):
        raise ValueError('Inconsistent batch records')
    root=job.parents[1]
    takes={}
    for clip in spec['film']['clips']:
        cid=clip['id']
        take=spec['expected'][cid][:16]
        if cid in known and known[cid]!=take:
            raise ValueError('Take outside approved batch')
        # A legacy manifest without the original request digest can report
        # previously saved takes, but cannot establish a newly found one.
        if cid not in known and cid not in spec.get('requests',{}): continue
        if not (root/'takes'/cid/ident(take)/'receipt.json').is_file():
            if cid in known: state.setdefault('unconfirmed',[]).append(cid)
            continue
        try:
            take_proof(job,spec,clip,take)
            resolve(root,cid+'/'+take)
        except (KeyError,ValueError,OSError,TypeError,AttributeError):
            state.setdefault('unconfirmed',[]).append(cid)
            continue
        takes[cid]=take
    state.update(saved=list(takes),takes=takes,remaining=[k for k in ids if k not in takes],
                 recovered=[k for k in takes if k not in known])


def attestation(job,row,transfer=False):
    """Bind a transfer to the approved list. Keep bulk digests out of normal output."""
    spec,ids=approval(job)
    saved=row.get('saved',[])
    takes=row.get('takes',{})
    # Legacy terminal batches recorded the ordered saved IDs, but no take
    # map. Require the full list, the exact approved take and its intact media.
    legacy=(not takes and not spec.get('requests') and not spec.get('bindings') and
            row.get('status')=='finished' and saved==ids and not row.get('failed') and not row.get('busy'))
    if legacy:
        from review import resolve
        takes={k:spec['expected'][k][:16] for k in ids}
        for k,t in takes.items(): resolve(job.parents[1],k+'/'+ident(t))
    if (row.get('reconcile_error') or set(takes)!=set(saved) or not set(takes)<=set(ids) or
            row['status']=='finished' and saved!=ids):
        raise ValueError('Batch is incomplete or legacy. Verify against approved.json before reusing.')
    proof={c['id']:take_proof(job,spec,c,takes[c['id']]) for c in spec['film']['clips'] if c['id'] in takes}
    if legacy: row.update(takes=takes,verified_legacy=True)
    result=dict(board=fingerprint(spec['film']),ids=ids,receipts=proof)
    if transfer:
        # The mirror can reuse an exact prior download without losing new inspection files.
        result['evidence']={}
        for cid,take in takes.items():
            folder=job.parents[1]/'takes'/cid/take
            try:
                result['evidence'][cid]={name:digest(folder/name) for name in EVIDENCE if (folder/name).is_file()}
            except OSError:
                pass  # A changing optional inspection cannot invalidate the native receipt.
        if len(takes)<len(ids) and set(spec.get('requests',{}))==set(ids):
            from direct import compile_clip
            # Only an exact request, binding and take may close a gap from a later retry.
            result['expected']={c['id']:[spec['expected'][c['id']][:16],
                spec['bindings'][c['id']] if 'bindings' in spec else
                fingerprint([spec['requests'][c['id']],compile_clip(spec['film'],c)])]
                for c in spec['film']['clips']}
    return result


def locate(root,key):
    """A submission ticket is unique to one SSH call, even on the same board."""
    batches=root/'batches'
    if not ident(key).startswith('submission-'): return batches/key
    matches=[p.parent for p in batches.glob('*/'+key) if p.is_file() and not p.is_symlink()]
    if len(matches)!=1:
        raise ValueError('Unconfirmed submission. Check server status before retrying.')
    approval(matches[0])
    return matches[0]


def wait(root,keys,timeout,proof=False):
    """One host call. Sleep outside the model, never queue or retry a render here."""
    if not 0<=timeout<=86400:
        raise ValueError('Wait between 0 and 86400 seconds')
    deadline=time.monotonic()+timeout
    jobs={k:locate(root,k) for k in keys}
    delay=.15
    # Verify media once on return, not on every poll of another active job.
    while True:
        # Inspect every key now so a missing job is reported even if another runs.
        states={k:snapshot(job) for k,job in jobs.items()}
        remaining=deadline-time.monotonic()
        if remaining<=0 or not any(active for active,_ in states.values()): break
        time.sleep(min(delay,remaining))
        delay=min(delay*1.7,10)
    rows={}
    for key,job in jobs.items():
        active,state=states[key]
        if not active and state['status'] in ('interrupted','needs review'):
            active,state=snapshot(job,recover=True)
        row={k:state[k] for k in ('status','saved','failed','busy','current','checks','takes','errors',
                                 'recovered','unconfirmed','reconcile_error') if state.get(k)}
        if 'remaining' in state: row['remaining']=state['remaining']
        if key!=job.name: row['batch_key']=job.name
        if active: row['active']=True
        elif proof: row['proof']=attestation(job,row,transfer=True)
        rows[key]=row
    print(json.dumps(rows,separators=(',',':')))
    return rows


def manifest(root, film, ids, gpu, cfg, screen=False):
    from film import get_takes
    if gpu < 0 or not ids or len(ids) != len(set(ids)):
        raise ValueError('Use one GPU and a nonempty list of distinct clips')
    by_id = {c['id']: c for c in film['clips']}
    data = dict(film, clips=[by_id[k] for k in ids])
    expected = {}
    requests = {}
    bindings = {}
    for clip in data['clips']:
        plan, request, snap, folder = get_takes(root, data, clip, cfg)
        if (folder/'binding.json').is_file():
            from prepare import same_binding
            original=load(folder/'binding.json')
            if not same_binding(original,plan):
                raise ValueError('The original binding for this take differs. Inspect before resubmitting.')
            plan=original
        requests[clip['id']]=fingerprint(request)
        bindings[clip['id']]=fingerprint([requests[clip['id']],plan])
        expected[clip['id']] = fingerprint(snap)
    spec=dict(film=data, gpu=gpu, expected=expected, requests=requests, bindings=bindings)
    if screen: spec['screen']=True
    return spec


def launch(root, film, ids, gpu, screen=False, *, _cycle=None):
    from cycle import folder,guard
    if _cycle is None: guard(root)
    else:
        managed=load(folder(root)/'state.json')
        if managed['phase']!='sending' or _cycle!=managed['token'] or list(managed['planned'])!=list(ids):
            raise ValueError('Unapproved batch')
    spec = manifest(root, film, ids, gpu, runtime(),screen)
    key = fingerprint(spec)[:16]
    if _cycle and key!=managed['expected']: raise ValueError('Batch changed during dispatch')
    job = root / 'batches' / key
    job.mkdir(parents=True, exist_ok=True)
    ticket=os.getenv('R3_SUBMISSION')
    if ticket:
        if not re.fullmatch(r'submission-[a-f0-9]{16}',ticket):
            raise ValueError('Invalid submission ticket')
        # Never infer this association from a matching title or clip list.
        (job/ticket).touch(exist_ok=False)
    with (job / 'active.lock').open('a') as lock:
        if not acquire(lock):
            print('Already active:', key)
            return key
        if (job/'approved.json').exists() and load(job/'approved.json')!=spec:
            raise ValueError('Existing batch differs from the approved plan')
        previous=load(job/'state.json') if (job/'state.json').exists() else None
        if previous and previous.get('status')=='finished':
            from review import resolve
            attestation(job,previous)
            for cid,take in previous['takes'].items(): resolve(root,cid+'/'+take)
            print('Submitted:',key,'already finished, verified existing media')
            return key
        write(job / 'approved.json', spec)
        write(job / 'state.json', dict(status='starting'))
        try:
            with (job / 'batch.log').open('ab') as log:
                p = subprocess.Popen(
                    [sys.executable, '-Bu', str(Path(__file__).resolve()), str(root), key],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True, pass_fds=(lock.fileno(),))
        except OSError:
            write(job/'state.json',previous or dict(status='interrupted'))
            raise
        print('Submitted:', key, 'PID', p.pid, 'on GPU', gpu, 'clips', *ids)
        return key


def screen_take(root,cid,take,cfg):
    from review import evidence
    from triage import assess
    folder=root/'takes'/cid/take
    data=evidence(root,cid+'/'+take,cfg.get('speech'))
    cue=assess(load(folder/'binding.json'),data,load(folder/'receipt.json')['facts'])
    return [cue['priority'],*cue['flags']]


def run_batch(root, key):
    from film import render
    job = root / 'batches' / ident(key)
    spec = load(job / 'approved.json')
    if fingerprint(spec)[:16] != key:
        raise ValueError('The queued plan changed')
    cfg = runtime()
    state = dict(pid=os.getpid(),saved=[],failed=[],busy=[],takes={},checks={},errors={})
    pending={}
    def collect(block=False):
        for cid,future in list(pending.items()):
            if not block and not future.done(): continue
            if not future.done():
                write(job/'state.json',dict(state,status='screening',current=cid))
            try:
                state['checks'][cid]=future.result()
            except Exception as exc:
                # Optional inspection cannot invalidate a verified native file.
                print('inspect',cid,type(exc).__name__,exc)
                state['checks'][cid]=['review','inspection_failed',type(exc).__name__]
            del pending[cid]

    # One CPU inspector per batch. It may overlap the next independent GPU request.
    with ThreadPoolExecutor(max_workers=1) as cpu:
        for clip in spec['film']['clips']:
            cid = clip['id']
            expected=spec['expected'][cid]
            take=expected[:16]
            write(job / 'state.json', dict(state, status='working', current=cid))
            try:
                render(root, spec['film'], [clip], spec['gpu'], cfg, expected)
            except BlockingIOError:
                state['busy'].append(cid)
                continue
            except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                state['failed'].append(cid)
                state['errors'][cid]=type(exc).__name__
                print(cid, type(exc).__name__, exc)
                continue
            state['saved'].append(cid)
            state['takes'][cid]=take
            write(job/'state.json',dict(state,status='working'))
            if spec.get('screen'):
                pending[cid]=cpu.submit(screen_take,root,cid,take,cfg)
                collect()
        collect(block=True)
    problems=state['failed'] or state['busy']
    write(job / 'state.json', dict(state, status='needs review' if problems else 'finished'))
    return int(bool(problems))


if __name__ == '__main__':
    sys.exit(run_batch(Path(sys.argv[1]), sys.argv[2]))
