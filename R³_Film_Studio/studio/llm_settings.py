"""Per installation. Never include credentials in project input or HTTP responses."""
import json, re, os, tempfile, fcntl, stat
from pathlib import Path

SERVICES={
 'doubao': ('Doubao','doubao-seed-2-0-pro-260215','https://ark.cn-beijing.volces.com/api/v3'),
 'glm': ('GLM','glm-4.6','https://open.bigmodel.cn/api/paas/v4'),
 'deepseek': ('DeepSeek','deepseek-v4-flash','https://api.deepseek.com'),
 'qwen': ('Qwen','qwen-plus','https://dashscope.aliyuncs.com/compatible-mode/v1'),
 'openai': ('OpenAI','gpt-4.1-mini','https://api.openai.com/v1'),
 'gemini': ('Gemini','gemini-2.5-flash','https://generativelanguage.googleapis.com/v1beta/models/')}
def folder(data):return Path(data)/'private-keys'
def file(data,k):
    if not isinstance(k,str) or k not in SERVICES:raise ValueError('不支持该服务商。')
    return folder(data)/(k+'.json')
def entry(data,k):
    p=file(data,k)
    if not p.exists():return {}
    if p.is_symlink() or p.parent.is_symlink() or stat.S_IMODE(p.stat().st_mode)!=0o600:raise RuntimeError('请检查密钥目录权限。')
    return json.loads(p.read_text())
def public(data):
    return [dict(id=k,label=n,model=v.get('model',m),configured=bool(v),host=u.split('/')[2]) for k,(n,m,u) in SERVICES.items() for v in [entry(data,k)]]
def update(data,b):
    k=b.get('provider');p=file(data,k);d=p.parent
    d.mkdir(mode=0o700,exist_ok=True)
    if d.is_symlink() or d.stat().st_mode&0o077:raise RuntimeError('密钥目录应只允许当前账户访问。')
    with (d/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if b.get('remove') is True:
            p.unlink(missing_ok=True)
        else:
            key=b.get('key') or entry(data,k).get('key','')
            m=b.get('model')
            if not isinstance(m,str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._:-]{0,109}',m) or (k=='gemini' and not re.fullmatch('gemini-[A-Za-z0-9.-]+',m)):
                raise ValueError('请输入正确的模型 ID。')
            if not isinstance(key,str) or not re.fullmatch('[!-~]{8,512}',key) or key in m:raise ValueError('请检查 API Key 格式。')
            with tempfile.NamedTemporaryFile('w',dir=d,delete=False) as t:
                json.dump(dict(key=key,model=m),t); t.flush();os.fsync(t.fileno())
            os.replace(t.name,p)
    return {'providers':public(data)}
def pin(data,profile,spec):
    public_only=True
    installed={x['id']:x['model'] for x in public(data) if x['configured']}
    needs={spec['writer_api'],spec['visual_api'],'gemini'}
    if not spec.get('cast'):needs.add(spec['cast_api'])
    missing=needs-installed.keys()
    if missing:raise ValueError('请先在模型与 API 中配置 '+', '.join(sorted(missing)))
    chosen={k:m for k,m in installed.items() if k in needs}
    if not (Path(profile['release'])/'lite/studio_routes.py').is_file():raise ValueError('缺少服务商适配器。')
    return dict(profile,studio_keys={'root':str(folder(data).resolve()),'models':chosen,'public_only':public_only})
def configure(cfg,profile,spec):
    setup=profile.get('studio_keys')
    if not setup:raise ValueError('请先配置模型与 API Key。')
    cfg['studio_keys']={**setup,'writer':spec['writer_api'],'cast':spec['cast_api'],'visual':spec['visual_api']}
    if 'gemini' in setup['models']:
        m=setup['models']['gemini']
        cfg['gemini_url']=SERVICES['gemini'][2]+m+':generateContent'
        cfg['observed_gemini_model']=m
        cfg['audio_provider']['portrait_review_model']=m
