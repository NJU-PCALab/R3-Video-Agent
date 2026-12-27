#!/usr/bin/env python3
"""Optional laptop client. Use an already provisioned, trusted SSH host. No agent on the GPU server."""
import os
import json
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from batch import EVIDENCE
from direct import get_plan, compile_clip, ident
from worker import load, digest, write, fingerprint

PROFILE = Path.home()/'.config'/'r3-film'/'remote.json'
ALLOWED = {'wait', 'images', 'prepare', 'render', 'queue', 'inspect', 'voice', 'status', 'doctor'}
ORIGINALS = ('request.json','binding.json','native.mp4','receipt.json')


def address(cfg):
    host = cfg['host']
    port = int(cfg.get('port', 22))
    if not re.fullmatch(r'(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9_][A-Za-z0-9_.-]*',host) or not 1<=port<=65535:
        raise ValueError('Use an SSH alias or user@host and numeric port')
    base = cfg['base'].rstrip('/')
    if not re.fullmatch(r'/[a-zA-Z0-9_./-]+',base) or '..' in base.split('/'):
        raise ValueError('Use a dedicated absolute server folder with simple characters')
    return host,base,['ssh','-o','BatchMode=yes','-o','ConnectTimeout=12','-o','ServerAliveInterval=30','-o','ServerAliveCountMax=3','-p',str(port)]


def verify_take(root,cid,take,proof):
    from review import resolve
    folder,receipt=resolve(root,ident(cid)+'/'+ident(take))
    binding=load(folder/'binding.json')
    if binding['id']!=cid or fingerprint([receipt,binding])!=proof:
        raise ValueError('Received a different take than the server verified')
    return fingerprint([receipt['request_sha256'],binding])


def receive(root,ssh,source,cid,take,proof,evidence=None):
    """Verify a staged take before changing the mirror. Never replace local edits."""
    if not re.fullmatch('[a-f0-9]{16}',take): raise ValueError('Unexpected take ID')
    rel='takes/'+ident(cid)+'/'+take
    dst=root/rel
    files=ORIGINALS+EVIDENCE
    if any(p.is_symlink() for p in (dst.parent.parent,dst.parent,dst)) or any(
            (dst/name).is_symlink() for name in files):
        raise ValueError('Refusing a link in the local take')
    if evidence is not None and set(evidence)<=set(EVIDENCE) and all(
            (dst/name).is_file() for name in (*ORIGINALS,*evidence)):
        verify_take(root,cid,take,proof)
        return any(digest(dst/name)!=value for name,value in evidence.items())
    # Use verified-by-checksum local files as rsync's basis on reconnect.
    basis=['--copy-dest='+str(dst.absolute())] if dst.is_dir() else []
    with tempfile.TemporaryDirectory(dir=root,prefix='.receiving-') as work:
        stage=Path(work)/rel
        stage.mkdir(parents=True)
        subprocess.run(['rsync','-rt','--checksum',*basis,'-e',shlex.join(ssh),
            *['--include='+p for p in files],'--exclude=*',source+'/'+rel+'/',str(stage)+'/'],check=True)
        verify_take(Path(work),cid,take,proof)
        dst.mkdir(parents=True,exist_ok=True)
        conflicts=[name for name in files if (stage/name).exists() and (dst/name).exists()
                   and digest(stage/name)!=digest(dst/name)]
        if any(name in ORIGINALS for name in conflicts):
            raise ValueError(f'Local take {cid}/{take} differs. Kept local files and pending batch.')
        for name in (ORIGINALS if conflicts else files):
            if (stage/name).is_file() and not (dst/name).exists():
                os.link(stage/name,dst/name)
        return bool(conflicts)


def matches(record,intent):
    return all(record.get(k)==v for k,v in intent.items())


def settle_retries(root,received):
    """Reconcile earlier partial collections using only exact verified downloads."""
    for path in (root/'.pending').glob('*.json'):
        if path.is_symlink(): continue
        try:
            item=load(path)
            expected=item.get('expected',{})
            if not expected or set(expected)!=set(item['ids']): continue
            if not any((cid,expected[cid][0]) in received for cid in item['remaining']): continue
            checked={}
            for cid,(take,claim) in expected.items():
                proof=item['receipts'].get(cid) or received.get((cid,take))
                if not proof: continue
                try:
                    observed=verify_take(root,cid,take,proof)
                except (KeyError,ValueError,OSError,TypeError):
                    continue
                if cid in item['receipts'] or observed==claim:
                    checked[cid]=proof
            missing=[cid for cid in item['ids'] if cid not in checked]
            if missing:
                write(path,dict(item,receipts={**item['receipts'],**checked},remaining=missing))
            else:
                path.unlink()
        except (ValueError,KeyError,TypeError,OSError,AttributeError,IndexError):
            # Preserve incomplete, legacy or modified records for an explicit collect.
            continue


def main(root, op, *args, _cycle=None):
    if op in ('queue','render'):
        from cycle import guard,folder
        if _cycle is None: guard(root)
        else:
            state=load(folder(root)/'state.json')
            if state['phase']!='sending' or state['token']!=_cycle or op!='queue':
                raise ValueError('Wrong cycle ticket')
    cfg = load(PROFILE)
    host, base, ssh = address(cfg)
    name = ident(root.name)
    folder = base+'/outputs/'+name
    def run(command, **kw):
        return subprocess.run(ssh+[host,'set -eu; umask 077; '+command],check=True,**kw)
    if op == 'put':
        # Never send a project directory, executables, runtime profiles or local journals.
        film = get_plan(root)
        for c in film['clips']:
            compile_clip(film,c)
        p = root/'film.json'
        revision = root/'.uploaded.json'
        known = load(revision)['sha'] if revision.exists() else ''
        current = digest(p)
        run(f'mkdir -p {folder}; cd {folder}; exec 9>.plan.lock; flock -x 9; '
            'if test -e film.json; then old=$(sha256sum film.json); old=${old%% *}; '
            f'test "$old" = {shlex.quote(known)} || test "$old" = {shlex.quote(current)} || '
            '{ echo "Remote plan differs. Compare or use a fresh project name." >&2; exit 2; }; fi; '
            'file=$(mktemp .plan.XXXXXX); cat > "$file"; '
            f'echo "{current}  $file" | sha256sum -c -; mv "$file" film.json',input=p.read_bytes())
        write(revision,dict(sha=current))
        return
    if op == 'pull':
        if not (root/'film.json').exists():
            raise ValueError('Start from the original film folder')
        if args not in ((),('--quiet',)):
            raise ValueError('Use pull [--quiet]')
        patterns=['*/','generated.png','sample.wav','receipt.json','request.json','binding.json',
                  'frames.jpg','listen.wav','evidence.json','native.mp4']
        # Only material, never scripts or secrets. No remote links, devices, deletion or runtime profiles.
        subprocess.run(['rsync','-rt','-e',shlex.join(ssh),'--exclude=/batches/','--exclude=/cuts/',
            '--exclude=/prepared/','--exclude=/queue_scripts/', *['--include='+p for p in patterns],
            '--exclude=*',host+':'+folder+'/',str(root)+'/'],check=True)
        if args: return
        from board import report
        report(root,get_plan(root))
        return
    collect=op=='collect'
    submission=op=='queue'
    if collect:
        op='wait'
        args=(*args,'--proof')
    if op not in ALLOWED:
        raise ValueError('Use put, pull, collect or one of '+', '.join(sorted(ALLOWED)))
    if op in ('queue','render','images','voice','prepare'):
        if not (root/'.uploaded.json').exists() or load(root/'.uploaded.json')['sha'] != digest(root/'film.json'):
            raise ValueError('Run put after checking your changes.')
    if op in ('queue','render'):
        from inventory import check_choices
        film=get_plan(root)
        by_id={c['id']:c for c in film['clips']}
        ids=[k for i,k in enumerate(args) if k in by_id and (not i or args[i-1]!='--gpu')]
        for key in ids:
            check_choices(root,film,by_id[key],compile_clip(film,by_id[key]))
    prefix='cd '+base+'; '
    if cfg.get('runtime'):
        prefix+='export R3_RUNTIME='+shlex.quote(cfg['runtime'])+'; '
    if cfg.get('media_bin'):
        prefix+='export PATH='+shlex.quote(cfg['media_bin'])+':"$PATH"; '
    if op in ('queue','render','images','voice','prepare'):
        prefix+=f'cd {folder}; exec 8>.plan.lock; flock -s 8; '
        prefix+=f'echo "{digest(root/"film.json")}  film.json" | sha256sum -c -; cd {base}; '
    if submission:
        ticket='submission-'+(_cycle or secrets.token_hex(8))
        prefix+=f'export R3_SUBMISSION={ticket}; '
    command=prefix+shlex.join([cfg.get('python','python3'),'-B',cfg['script'],folder,op,*args])
    if not (collect or submission):
        run(command)
        return
    if submission:
        intent=dict(ids=ids,board=fingerprint(dict(film,clips=[by_id[k] for k in ids])))
        uncertain=root/'.pending'/(ticket+'.json')
        if uncertain.exists(): raise ValueError('Submission ticket already exists')
        write(uncertain,dict(intent,submission=ticket))
    response=run(command,stdout=subprocess.PIPE,text=True).stdout
    if submission:
        if isinstance(response,str):
            match=re.search(r'^(?:Already active|Submitted): ([a-f0-9]{16})',response,re.M)
            if match:
                pending=root/'.pending'/(match[1]+'.json')
                if pending.exists():
                    if not matches(load(pending),intent):
                        raise ValueError('Batch key differs from the pending submission')
                else:
                    write(pending,intent)
                if not _cycle: uncertain.unlink(missing_ok=True)
            print(response,end='')
            if match: return match[1]
        return
    rows=json.loads(response)
    if set(rows)!={arg for arg in args if re.fullmatch('(?:submission-)?[a-f0-9]{16}',arg)}:
        raise ValueError('Unexpected batch key')
    received={}
    for key,state in rows.items():
        if state.get('active'): continue
        ident(key)
        proof=state.pop('proof')
        pending=root/'.pending'/(key+'.json')
        intent=dict(ids=proof['ids'],board=proof['board'])
        record=load(pending) if pending.exists() else None
        ticket=key.startswith('submission-')
        if ticket and (record is not None and record.get('submission')!=key or
                not re.fullmatch('[a-f0-9]{16}',state.get('batch_key',''))):
            raise ValueError('Missing original submission ticket')
        if record is not None and not matches(record,intent):
            raise ValueError('Submission differs from remote manifest')
        takes=state.get('takes',{})
        remaining=[cid for cid in intent['ids'] if cid not in takes]
        if (not intent['ids'] or len(set(intent['ids']))!=len(intent['ids'])
                or set(takes)!=set(state.get('saved',[])) or set(takes)!=set(proof['receipts'])
                or not set(takes)<=set(intent['ids']) or state['status']=='finished' and remaining):
            raise ValueError('Legacy batch: use pull and verify take IDs')
        if ticket and record is None:
            # A completed ticket may have been retired by another collection.
            # Never import new originals with no local intent to compare.
            if remaining: raise ValueError('Missing original submission ticket')
            for cid,take in takes.items(): verify_take(root,cid,take,proof['receipts'][cid])
        for cid,take in takes.items():
            if receive(root,ssh,host+':'+folder,cid,take,proof['receipts'][cid],proof.get('evidence',{}).get(cid)):
                state.setdefault('kept_local_evidence',[]).append(cid)
            received[cid,take]=proof['receipts'][cid]
        if remaining:
            state['remaining']=remaining
            if record is not None:
                write(pending,dict(record,remaining=remaining,expected=proof.get('expected',{}),receipts=proof['receipts']))
        elif not state.get('reconcile_error'):
            pending.unlink(missing_ok=True)
            legacy=root/'.pending'/('submission-'+intent['board'][:16]+'.json')
            if legacy.is_file() and load(legacy)==intent: legacy.unlink()
    if received: settle_retries(root,received)
    print(json.dumps(rows,separators=(',',':')))
    return rows


if __name__ == '__main__':
    try:
        if len(sys.argv)<3:
            raise ValueError('Usage: remote.py FILM_FOLDER COMMAND [ARGS]. See references/remote.md.')
        main(Path(sys.argv[1]).resolve(),*sys.argv[2:])
    except (OSError,ValueError,KeyError,subprocess.CalledProcessError) as exc:
        sys.exit('R³ remote: '+str(exc))
