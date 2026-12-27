"""Local GPU bridge. No SDK, cloud calls or model imports in the Codex process."""
import json, os, subprocess, sys
from pathlib import Path

def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))

def write(p,data):
    p=Path(p)
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    tmp.replace(p)

def digest(path):
    import hashlib
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for block in iter(lambda:f.read(1048576),b""): h.update(block)
    return h.hexdigest()

def fingerprint(data):
    import hashlib
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def runtime():
    from environment import settings
    return settings()

def command(kind, cfg, gpu, dest):
    if not str(gpu).isdigit(): raise ValueError("Expected one GPU index")
    scripts=Path(cfg['workers'])/'scripts'
    locks=Path(cfg['locks'])
    req=dest/'request.json'
    if kind=='image':
        a=cfg['image']
        return [a['python'],str(scripts/'avh_model_worker.py'),'--kind','image','--model-path',a['model_path'],
                '--lock-dir',str(locks),'--device',str(gpu),'--request',str(req),'--response',str(dest/'response.json')]
    a=cfg['video']
    return [a['diffsynth_python'],str(scripts/'h3_diffsynth_worker.py'),'--project',a['diffsynth_project'],
            '--weights',a['ref2va_weights'],'--request',str(req),'--output',str(dest/'native.mp4'),
            '--width',str(a.get('export_width',1344)),'--height',str(a.get('export_height',768)),
            '--acceleration-profile','pika6_ref2va','--steps','6','--lock-file',str(locks/f'gpu_{gpu}.lock'),
            '--attention-backend',a.get('attention_backend','auto'),
            '--pika-ref2va-lora-path',a['pika_ref2va_lora_path'],'--pika-ref2va-lora-sha256',a['pika_ref2va_lora_sha256'],
            *(['--ref-image-short-edge',str(a['ref_image_short_edge'])] if a.get('ref_image_short_edge') else [])]

def execute(kind, cfg, gpu, dest, request, check):
    import fcntl
    dest=dest.resolve()
    dest.mkdir(parents=True,exist_ok=True)
    out=dest/('generated.png' if kind=='image' else 'native.mp4')
    receipt=dest/'receipt.json'
    with (dest/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        req=dest/'request.json'
        if req.exists() and load(req)!=request: raise ValueError("Request collision, use a fresh take")
        if receipt.exists():
            info=load(receipt)
            if not req.exists() or info['request_sha256']!=fingerprint(request):
                raise ValueError(f"Missing or changed request: {req}")
            if digest(out)!=info['sha256']: raise ValueError(f"Damaged output: {out}")
            if 'binding_sha256' in info and fingerprint(load(dest/'binding.json'))!=info['binding_sha256']:
                raise ValueError('Binding changed after rendering')
            return out
        if not req.exists() and out.exists():
            raise ValueError(f'Unconfirmed output without an original request at {dest}')
        if not req.exists(): write(req,request)
        state=dest/'worker_status.json'
        # A previously orphaned child inherits run.lock until it exits.
        complete=(kind=='image' and (dest/'response.json').exists() and load(dest/'response.json').get('ok')) or (
            kind=='video' and state.exists() and load(state).get('status')=='completed')
        if not (out.exists() and complete):
            if out.exists(): raise ValueError(f"Unconfirmed output: inspect {dest} before repeating")
            cmd=command(kind,cfg,gpu,dest)
            print("render",dest.name,"GPU",gpu,flush=True)
            env=dict(os.environ,CUDA_VISIBLE_DEVICES=str(gpu),PYTHONDONTWRITEBYTECODE="1",HF_HUB_OFFLINE="1",
                     TRANSFORMERS_OFFLINE="1",TOKENIZERS_PARALLELISM="false")
            if cfg.get("media_bin"): env["PATH"]=cfg["media_bin"]+os.pathsep+env["PATH"]
            with (dest/'worker.log').open('ab') as log:
                result=subprocess.run(cmd,cwd=dest,stdout=log,stderr=subprocess.STDOUT,env=env,
                                      pass_fds=(lock.fileno(),),timeout=cfg.get('timeout',2400))
            if result.returncode: raise RuntimeError(f"Worker failed. Inspect {dest}/worker.log")
        facts=check(out)
        info=dict(sha256=digest(out),request_sha256=fingerprint(request),facts=facts)
        if kind=='video' and (dest/'binding.json').is_file():
            info['binding_sha256']=fingerprint(load(dest/'binding.json'))
        write(receipt,info)
        return out

def png(path):
    import struct
    with open(path,'rb') as f:
        head=f.read(24)
        f.seek(-12,2)
        if head[:8]!=b'\x89PNG\r\n\x1a\n' or f.read(8)[4:]!=b'IEND': raise ValueError(f"Broken PNG {path}")
    return dict(zip(('width','height'),struct.unpack('>II',head[16:])))

def image_request(row):
    return dict(prompt=row['prompt'],seed=row['seed'],height=row.get('height',768),width=row.get('width',1344),
                parameters=dict(num_inference_steps=row.get('steps',40),true_cfg_scale=1.0))


def image_dir(root,name,row,assets=None):
    if row.get('parents'):
        from sources import image_spec
        return image_spec(root,assets if assets is not None else load(root/'film.json')['assets'],name)[0]
    return root/'images'/(name+'-'+fingerprint(image_request(row))[:16])


def images(root,names,gpu):
    from sources import dependencies,image_spec,verify_image
    cfg=runtime()
    assets=load(root/'film.json')['assets']
    for key in dependencies(assets,names):
        dest,req=image_spec(root,assets,key,verify=True)
        if (dest/'receipt.json').is_file():
            verify_image(dest,req)
            print('reused',key,dest.name,flush=True)
            continue
        def check(path):
            facts=png(path)
            if req.get('parent_images'):
                response=load(dest/'response.json')
                if response.get('parent_hashes')!=[p['sha256'] for p in req['parent_images']]:
                    raise ValueError(f'Qwen did not confirm the expected parent images for {key}')
            return facts
        print(execute('image',cfg,gpu,dest,req,check),flush=True)


if __name__=='__main__':
    images(Path(sys.argv[1]).resolve(),sys.argv[3:],int(sys.argv[2]))
