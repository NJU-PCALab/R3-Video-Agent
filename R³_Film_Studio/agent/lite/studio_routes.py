"""Pinned public providers for Film Studio jobs. The vault stays outside the run."""
import json,stat
from pathlib import Path
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.error import HTTPError

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,url):
        raise HTTPError(req.full_url,code,'Redirect refused',headers,fp)
def send(req,timeout):return build_opener(NoRedirect).open(req,timeout=timeout)
def headers(cfg,k):
    item=cfg['studio_keys']
    if k not in SERVICES or k not in item['models']:raise ValueError('Missing provider configuration')
    f=Path(item['root'])/(k+'.json')
    if f.is_symlink() or not f.is_file() or stat.S_IMODE(f.stat().st_mode)!=0o600:raise ValueError('Private key unavailable')
    key=json.loads(f.read_text())['key']
    return {'Content-Type':'application/json',**({'x-goog-api-key':key} if k=='gemini' else {'Authorization':'Bearer '+key})}
def route(cfg,name,provider,media):
    item=cfg.get('studio_keys')
    if not item:raise ValueError('Configure providers in Film Studio')
    if media:
        k=item['visual'] if provider=='doubao' else 'gemini'
    else:
        k=item['cast'] if name.startswith('studio/cast') else item['writer']
    if k not in item['models']:
        raise ValueError('Selected provider was not configured')
    return (k if k in ('gemini','doubao') else 'glm'),k
def endpoint(cfg,k):
    url=SERVICES[k][2]
    if k=='gemini':return url+cfg['studio_keys']['models'][k]+':generateContent'
    return url+'/chat/completions'
SERVICES={
 'doubao': ('Doubao','doubao-seed-2-0-pro-260215','https://ark.cn-beijing.volces.com/api/v3'),
 'glm': ('GLM','glm-4.6','https://open.bigmodel.cn/api/paas/v4'),
 'deepseek': ('DeepSeek','deepseek-v4-flash','https://api.deepseek.com'),
 'qwen': ('Qwen','qwen-plus','https://dashscope.aliyuncs.com/compatible-mode/v1'),
 'openai': ('OpenAI','gpt-4.1-mini','https://api.openai.com/v1'),
 'gemini': ('Gemini','gemini-2.5-flash','https://generativelanguage.googleapis.com/v1beta/models/')}
