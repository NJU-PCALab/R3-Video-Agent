import sys, tempfile, json, unittest
from unittest.mock import Mock,patch
from pathlib import Path
sys.path[:0]=['studio','agent']
import llm_settings as keys,production
from lite import studio_routes as sr
from lite.providers import Models
class TestRoutes(unittest.TestCase):
 def setUp(self):
    self.t=tempfile.TemporaryDirectory()
    self.d=Path(self.t.name)
    self.addCleanup(self.t.cleanup)
    self.profile=dict(release='agent',public_only=True)
    for k,(_,m,_) in keys.SERVICES.items():
        msg=keys.update(self.d,dict(provider=k,model=m,key='fake-private-'+k))
        self.assertNotIn('fake-private',str(msg))
        self.assertEqual(keys.file(self.d,k).stat().st_mode&0o777,0o600)
 def run_call(self,k,kind,media=False):
    spec=dict(writer_api=k,cast_api=k,visual_api='gemini',cast={})
    p=keys.pin(self.d,self.profile,spec)
    cfg=dict(text_route={},doubao_route={},audio_provider={})
    keys.configure(cfg,p,spec)
    assert 'fake-private' not in str(cfg)
    store=Mock(run=self.d/'run',data={'accounted_operations':{}})
    m=Models(store,cfg)
    expected='gemini' if media else k
    fake=Mock(status=200,headers={})
    fake.read.return_value=json.dumps({'choices':[{'message':{'content':'{}'}}]} if expected!='gemini' else {'candidates':[{'content':{'parts':[{'text':'{}'}]},'finishReason':'STOP'}],'usageMetadata':{'totalTokenCount':1}}).encode()
    ctx=Mock();ctx.__enter__=Mock(return_value=fake);ctx.__exit__=Mock(return_value=False)
    f=self.d/'pic.jpg';f.write_bytes(b'sample')
    with patch.object(sr,'send',return_value=ctx) as send,patch('urllib.request.urlopen',side_effect=AssertionError('network')),patch.object(m,'_wait_rate'):
        m.text(kind+'_'+k,'JSON','story',media=[str(f)] if media else [],provider='doubao' if media else 'glm')
        request=send.call_args[0][0]
        assert request.full_url.startswith(keys.SERVICES[expected][2])
        assert ('fake-private-'+expected) in str(request.headers)
        if expected!='gemini':assert json.loads(request.data)['model']==keys.SERVICES[expected][1]
        assert all(b'fake-private' not in t.read_bytes() for t in store.run.rglob('*') if t.is_file())
 def test_keys(self):
    with self.assertRaises(ValueError):keys.update(self.d,dict(provider='../wrong',key='bogus1234',model='m'))
    with self.assertRaises(ValueError):keys.update(self.d,dict(provider='glm',key='bogus1234',model='https://wrong'))
    keys.update(self.d,dict(provider='glm',remove=True))
    with self.assertRaises(ValueError):keys.pin(self.d,self.profile,dict(writer_api='glm',cast_api='glm',visual_api='gemini'))
 def test_independent_roles(self):
    spec=production.source_input(dict(title="Local demo",prompt="A story at sea.",writer_api='deepseek',cast_api='glm',visual_api='doubao'))
    cfg={'audio_provider':{}}
    keys.configure(cfg,keys.pin(self.d,self.profile,spec),spec)
    for name,provider,media,k in [('screenplay/initial','glm',False,'deepseek'),('director/scene_2','glm',False,'deepseek'),('studio/cast/format_1','glm',False,'glm'),('review/visual','doubao',True,'doubao'),('review/av','gemini',True,'gemini')]:
       selected=production.dispatch_provider({'writer':'deepseek','visual':'doubao'},name,provider,media)
       self.assertEqual(sr.route(cfg,name,selected,media)[1],k)
       self.assertIn('fake-private-'+k,str(sr.headers(cfg,k)))
 def test_visual(self):self.run_call('deepseek','review/visual',True)
for k in keys.SERVICES:
 for stage in ['screenplay/initial','studio/cast','shooting_director']:
    setattr(TestRoutes,'test_'+k+'_'+stage.replace('/','_'),lambda self,k=k,stage=stage:self.run_call(k,stage))
if __name__ == '__main__': unittest.main()
