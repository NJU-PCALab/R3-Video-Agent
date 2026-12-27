"""Resolve Qwen edits by the ordered source pixels. Paths never determine identity."""
import re
from worker import load, digest, fingerprint, image_request


def dependencies(assets, ids):
    """Unique topological order for explicitly requested assets and their inputs."""
    result = {}
    stack = set()
    def visit(key):
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', key) or key not in assets:
            raise ValueError(f'Unknown image {key!r}')
        if key in result:
            return
        if key in stack:
            raise ValueError(f'Circular image parents at {key}')
        parents = assets[key].get('parents', [])
        if (not isinstance(parents, list) or len(parents)>10 or
                any(not isinstance(p,str) for p in parents) or len(set(parents))!=len(parents)):
            raise ValueError(f'Use up to 10 distinct parent IDs on {key}')
        stack.add(key)
        for p in parents:
            visit(p)
        stack.remove(key)
        result[key] = parents
    for key in ids:
        visit(key)
    return result


def image_spec(root, assets, key, *, verify=False, cache=None):
    """Local & SSH mirrors agree on directory names even when native file paths differ."""
    built = {}
    for name,parents in dependencies(assets,[key]).items():
        row = assets[name]
        req = image_request(row)
        if parents:
            sources = []
            for p in parents:
                folder,spec = built[p]
                path = folder/'generated.png'
                if verify:
                    sha = verify_image(folder, spec, cache)
                else:
                    try:
                        sha = load(folder/'receipt.json')['sha256']
                    except (OSError,ValueError,TypeError,KeyError):
                        sha = None
                sources.append(dict(path=str(path.resolve()),sha256=sha))
            # Avoid recreating the edit's source noise even if an authored seed repeats.
            taken = {built[p][1]['seed'] for p in parents}
            if req['seed'] in taken:
                seed = int(fingerprint([name,portable(req)])[:8],16)
                while seed in taken:
                    seed = (seed + 1) % (2**32)
                req['seed'] = seed
            req['parent_images'] = sources
        token = fingerprint(portable(req))[:16]
        built[name]=(root/'images'/f'{name}-{token}',req)
    return built[key]


def portable(req):
    if 'parent_images' not in req:
        return req
    return dict(req, parent_images=[p['sha256'] for p in req['parent_images']])


def verified_hash(path, cache=None):
    if cache is None:
        return digest(path)
    st=path.stat()
    k=(path,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    if k not in cache:
        cache[k]=digest(path)
    return cache[k]


def verify_image(folder, spec, cache=None):
    path = folder/'generated.png'
    info = load(folder/'receipt.json')
    sha = verified_hash(path,cache)
    if sha != info['sha256']:
        raise ValueError(f'Changed input {path}')
    if 'parent_images' in spec or 'request_sha256' in info:
        stored=load(folder/'request.json')
        if info.get('request_sha256')!=fingerprint(stored) or portable(stored)!=portable(spec):
            raise ValueError(f'Image request/parents differ for {folder.name}')
    elif (folder/'request.json').is_file() and load(folder/'request.json')!=spec:
        raise ValueError(f'Image request differs for {folder.name}')
    return sha



def voice_seconds(path,info,cache=None):
    """Time the PCM material H3 will read, including files from older receipts."""
    import wave
    if cache is None: cache={}
    st=path.stat()
    k=('pcm',path,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    if k not in cache:
        try:
            with wave.open(str(path),'rb') as w:
                n,rate=w.getnframes(),w.getframerate()
                if rate<=0 or not 2*rate<=n<=15*rate:
                    raise ValueError('Each H3 voice sample must last 2–15 seconds')
                w.setpos(n-1)
                if len(w.readframes(1))!=w.getnchannels()*w.getsampwidth():
                    raise ValueError('Truncated voice sample')
                cache[k]=n/rate
        except (wave.Error,EOFError) as err:
            raise ValueError('Expected PCM WAV voice sample') from err
    n=cache[k]
    if 'end' in info and 'start' in info and abs(n-(info['end']-info['start']))>0.05:
        raise ValueError('Voice sample differs from its extraction window')
    return n
