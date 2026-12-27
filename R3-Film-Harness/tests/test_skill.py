"""No API, downloads, weights or GPU. Exercise only real CLI and media boundaries."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'r3-film'
F = SKILL / 'scripts' / 'film.py'
sys.path.insert(0, str(F.parent))
import batch
import board
import cut
import direct
import environment
import film
import review
import worker

class Project(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='film space ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = worker.load(SKILL / 'assets' / 'example.json')
        self.clip = self.project['clips'][0]
        self.save()

    def save(self):
        worker.write(self.root / 'film.json', self.project)

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', str(F), str(self.root), *args],
                              text=True, capture_output=True, timeout=12)

    def plan(self):
        return direct.compile_clip(self.project, self.clip)

    def attach(self):
        for key, item in self.project['assets'].items():
            d = worker.image_dir(self.root, key, item)
            d.mkdir(parents=True)
            data = d / 'generated.png'
            data.write_bytes(key.encode())
            worker.write(d / 'receipt.json', dict(sha256=worker.digest(data)))

    def voice(self, who, alias):
        d = self.root / 'voices' / alias
        d.mkdir(parents=True)
        sample = d / 'sample.wav'
        import wave
        with wave.open(str(sample), 'wb') as stub:
            stub.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
            stub.writeframes(bytes(32000))  # Two seconds of empty PCM for binding tests.
        worker.write(d / 'receipt.json', dict(sha256=worker.digest(sample), speaker=who))

    def bind(self):
        return direct.bind(self.root, self.project, self.plan())

class Plan(Project):
    def test_plan_without_configuration_and_escape(self):
        self.project['title'] = '</script><script>alert(1)</script>'
        self.save()
        with patch.dict(os.environ, R3_RUNTIME=str(self.root / 'missing')):
            self.assertEqual(self.cli('plan').returncode, 0)
            self.assertEqual(self.cli('doctor').returncode, 2)
        self.assertNotIn(self.project['title'], (self.root / 'board.html').read_text())
        self.assertNotEqual(self.cli('init').returncode, 0)
        self.assertEqual(worker.load(self.root / 'film.json'), self.project)

    def test_voice_leak_advisory(self):
        ev=dict(text='海边He is ready to go我这辈子',vad=[dict(start=1,end=2)])
        phrase='He is ready to go'
        self.assertEqual(review.possible_spoken_direction(phrase+'.',ev),[phrase])
        self.assertEqual(review.possible_spoken_direction('<d>'+phrase+'</d>',ev),[])
        self.assertEqual(review.possible_spoken_direction(phrase,dict(ev,vad=[])),[])

    def test_revise_reaches_bound_prompt(self):
        self.attach()
        original = self.bind()
        self.clip['shots'][1]['view'] = 'a close insert of a thumb ringing the bell of @shop.'
        next_request = self.bind()
        self.assertNotEqual(original['prompt'], next_request['prompt'])
        self.assertNotIn('jumping on', next_request['prompt'])
        self.assertIn('thumb ringing', next_request['prompt'])
        self.assertEqual(original['conditions'], next_request['conditions'])
        self.assertEqual(next_request['prompt'].count('明天再来'), 1)
        self.assertIn('At 00:06.000, hard cut', next_request['prompt'])

    def test_director_notes_are_never_dialogue_or_summary(self):
        self.attach()
        self.clip['intent']='He is ready to go.'
        self.clip['beat']='This is a private note.'
        result=self.bind()['prompt']
        self.assertNotIn('He is ready',result)
        self.assertNotIn('private note',result)
        self.assertIn('Rainy storefront',result)
        del self.clip['setup']
        self.assertNotIn('He is ready',self.bind()['prompt'])

    def test_replan_and_remember(self):
        original = self.plan()
        future = copy.deepcopy(self.clip)
        future.update(id='c02', seed=9100)
        self.project['clips'].append(future)
        before = direct.compile_clip(self.project, future)
        future['shots'][0]['view'] = 'A soaked @yan stands beside @shop.'
        self.assertNotEqual(before, direct.compile_clip(self.project, future))
        self.assertEqual(original, self.plan())
        cut.record(self.root, 'remember', 'c01', 'Keep the coat wet', evidence='rain at 1.2 s')
        cut.record(self.root, 'replan', 'c02', 'Wet coat')
        self.assertEqual([e['op'] for e in cut.history(self.root)], ['remember','replan'])

    def test_warnings_do_not_interrupt(self):
        self.clip['shots'][0]['s'] = 0.3
        self.assertTrue(self.plan()['warnings'])

    def test_invalid_ids_and_duration(self):
        for name in ('a/b', '..', 'a!', ''):
            with self.assertRaises(ValueError):
                direct.ident(name)
        self.clip['shots'][1]['s'] = 9
        with self.assertRaisesRegex(ValueError, '15s'):
            self.plan()
        self.project['clips'].append(self.clip)
        self.save()
        with self.assertRaisesRegex(ValueError, 'Repeated'):
            direct.get_plan(self.root)

    def test_wrong_speaker_and_missing_asset(self):
        shot = self.clip['shots'][0]
        for invalid in ('ghost', 'shop'):
            shot['lines'][0][0] = invalid
            with self.assertRaisesRegex(ValueError, 'Speaker'):
                self.plan()
        shot['view'] = 'The @phantom.'
        with self.assertRaisesRegex(ValueError, 'Unknown reference'):
            self.plan()

    def test_voice_order_and_identity(self):
        self.project['assets']['lin'] = dict(self.project['assets']['yan'], seed=88001)
        self.clip['shots'][2].update(view='@lin and @yan',lines=[['lin','进来吧。']])
        self.clip['voices'] = {'lin':'second','yan':'first'}
        self.attach()
        self.voice('lin','second')
        self.voice('yan','first')
        result = self.bind()
        self.assertEqual([x['type'] for x in result['conditions']], ['image']*3+['audio']*2)
        self.assertIn('/first/', result['conditions'][3]['uri'])
        self.clip['voices'] = {'lin':'second'}
        self.assertNotIn('<Audio 2>', self.bind()['prompt'])
        self.clip['voices']['lin'] = 'first'
        with self.assertRaisesRegex(ValueError, 'belong'):
            self.bind()

    def test_no_spoken_stage_directions(self):
        self.clip['shots'][0]['lines'][0][1]='（叹气）'
        with self.assertRaisesRegex(ValueError, 'performance'):
            self.plan()
        self.clip['shots'][0].pop('lines')
        self.assertNotIn('<d>', self.plan()['prompt'])
        self.assertNotIn('<Audio', self.plan()['prompt'])

    def test_asset_modification_invalidates_binding(self):
        self.attach()
        self.bind()
        item = self.project['assets']['yan']
        old = worker.image_dir(self.root, 'yan', item)
        (old / 'generated.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Changed'):
            self.bind()
        item['prompt'] += ' holding a letter'
        self.assertNotEqual(old, worker.image_dir(self.root, 'yan', item))
        with self.assertRaises(FileNotFoundError):
            self.bind()

    def test_runtime_whitelist(self):
        cfg=self.root / 'private.json'
        worker.write(cfg,dict(video=dict(key='do not copy'), image=dict(python='/opt/bin',model_path='/opt/img')))
        with patch.dict(os.environ,R3_RUNTIME=str(cfg)):
            self.assertNotIn('do not copy', str(environment.settings()))

@unittest.skipUnless(os.name=='posix','Uses POSIX file locks')
class Recovery(Project):
    def test_adopt_orphan_and_no_duplicate(self):
        request=dict(prompt='one')
        media=self.root / 'native.mp4'
        media.write_bytes(b'stub')
        worker.write(self.root / 'request.json',request)
        with self.assertRaisesRegex(ValueError,'Unconfirmed'):
            worker.execute('video',{},0,self.root,request,lambda f:{})
        worker.write(self.root / 'worker_status.json', dict(status='completed'))
        with patch('worker.subprocess.run') as run:
            first=worker.execute('video',{},0,self.root,request,lambda f:dict(heard=True))
            self.assertEqual(first, worker.execute('video',{},0,self.root,request,None))
            run.assert_not_called()
        with self.assertRaisesRegex(ValueError,'collision'):
            worker.execute('video',{},0,self.root,dict(prompt='other'),None)
        media.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'Damaged'):
            worker.execute('video',{},0,self.root,request,None)

    def test_interlocked(self):
        with (self.root/'run.lock').open('a') as lock:
            self.assertTrue(batch.acquire(lock))
            with self.assertRaises(BlockingIOError):
                worker.execute('video',{},0,self.root,{},None)
        self.assertFalse((self.root/'request.json').exists())

    def test_job_snapshot(self):
        self.attach()
        cfg = dict(workers=str(SKILL/'renderer'), video=dict())
        spec=batch.manifest(self.root,self.project,['c01'],0,cfg)
        self.clip['seed'] += 1
        with self.assertRaisesRegex(ValueError,'changed after queueing'):
            film.render(self.root,self.project,[self.clip],0,cfg,spec['expected']['c01'])
        self.assertFalse((self.root/'takes').exists())

@unittest.skipUnless(os.name=='posix' and shutil.which('ffprobe') and shutil.which('ffmpeg'),'needs POSIX and FFmpeg')
class OfflineShoot(Project):
    def setUp(self):
        super().setUp()
        self.attach()
        self.clip['shots'][0]['s']=0.5
        self.clip['shots'][1]['s']=0.5
        self.clip['shots'][2]['s']=1
        self.project['clips'].append(dict(self.clip,id='c02',seed=4))
        self.save()
        d=self.root/'fake'/'scripts'
        d.mkdir(parents=True)
        self.src=self.root/'fixture.mp4'
        # Test chart and digital silence only. No model is involved.
        review.run('-f','lavfi','-i','testsrc2=size=224x128:rate=24','-f','lavfi','-i',
                   'anullsrc=r=48000:cl=mono','-t','2','-c:v','libx264','-c:a','aac',self.src)
        (d/'h3_diffsynth_worker.py').write_text("""
import json, sys, time, shutil
from pathlib import Path
path=Path(sys.argv[sys.argv.index('--output')+1])
with open('runs','a') as f: f.write('1')
time.sleep(.55)
shutil.copyfile(Path(__file__).resolve().parents[2]/'fixture.mp4',path)
Path('worker_status.json').write_text(json.dumps(dict(status='completed')))
""")
        cfg=self.root/'runtime.json'
        worker.write(cfg,dict(workers=str(d.parent),image=dict(python='/unused',model_path='/unused'),
            video=dict(diffsynth_python=sys.executable,diffsynth_project='/unused',ref2va_weights='/unused',
                       pika_ref2va_lora_path='/unused')))
        env=patch.dict(os.environ,R3_RUNTIME=str(cfg))
        env.start()
        self.addCleanup(env.stop)

    def test_detached_and_restart(self):
        first=self.cli('queue','c01','c02')
        self.assertEqual(first.returncode,0,first.stderr)
        # The submitting CLI has exited. Edit the story on disk before the second job.
        again=self.cli('queue','c01','c02')
        self.assertIn('Already active',again.stdout)
        self.project['clips'][1]['seed']=8
        self.save()
        state=next((self.root/'batches').glob('*/state.json'))
        for _ in range(120):
            if worker.load(state)['status'] in ['finished','needs review']:
                break
            time.sleep(.1)
        self.assertEqual(worker.load(state)['saved'],['c01','c02'],state.with_name('batch.log').read_text())
        folder=review.resolve(self.root,'c02')[0]
        self.assertEqual(worker.load(folder/'request.json')['seed'],4)
        self.assertEqual(self.cli('render','c01').returncode,0)
        self.assertEqual(review.resolve(self.root,'c01')[0].joinpath('runs').read_text(),'1')

    def test_inspect_choose_export_revise(self):
        result=self.cli('render','c01','c02')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(self.cli('inspect','c01').returncode,0)
        folder,_=review.resolve(self.root,'c01')
        self.assertTrue((folder/'frames.jpg').exists())
        self.assertEqual(self.cli('voice','c01','yan','0.2','1.5').returncode,0)
        self.assertNotEqual(self.cli('voice','c01','other','0.2','1.5').returncode,0)
        cut.select(self.root,'c01','head cut',start=.25,end=1.75,crop=[20,0,0,140,80])
        with self.assertRaisesRegex(ValueError,'remaining'):
            cut.export(self.root,self.project,'master',False,film.avcheck)
        cut.select(self.root,'c02','tail cut',end=1.5)
        self.clip['seed']+=11
        self.save()
        self.assertEqual(self.cli('render','c01').returncode,0)
        with self.assertRaisesRegex(ValueError,'2 completed'):
            review.resolve(self.root,'c01')
        with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(RuntimeError):
            cut.export(self.root,self.project,'master',False,unittest.mock.Mock(side_effect=RuntimeError))
        self.assertFalse((self.root/'cuts'/'master').exists())
        exported=self.cli('export','master')
        self.assertEqual(exported.returncode,0,exported.stderr)
        master=self.root/'cuts'/'master'
        self.assertEqual(film.avcheck(master/'film.mp4')['frames'],72)
        self.assertEqual(worker.load(master/'edit.json')['timeline'][0]['take'],folder.name)
        self.assertNotEqual(self.cli('export','master').returncode,0)
        with self.assertRaises(ValueError):
            cut.select(self.root,'c01/'+folder.name,'invalid',omit=[18,80])
        with self.assertRaises(ValueError):
            cut.select(self.root,'c01/'+folder.name,'invalid gain',gain=float('nan'))
        cut.select(self.root,'c01/'+folder.name,'internal removal',omit=[12,24],gain=-2.5)
        self.assertEqual(cut.selected(self.root)['c01']['gain_db'],-2.5)
        result=self.cli('export','short','--through','c01')
        self.assertEqual(result.returncode,0,result.stderr)
        edit=worker.load(self.root/'cuts'/'short'/'edit.json')
        self.assertEqual(edit['facts']['frames'],36)
        self.assertEqual(edit['missing'],['c02'])
        self.assertTrue((self.root/'cuts'/'short'/'preview.mp4').is_file())
        self.assertTrue((self.root/'cuts'/'short'/'poster.jpg').is_file())

class Remote(Project):
    def test_ssh_address_and_port(self):
        import remote
        cfg = dict(host='screen@render-node', base='/opt/films', port=123)
        self.assertEqual(remote.address(cfg)[2][-1], '123')
        for key,value in [('host','-oProxyCommand=other'), ('host','k;rm'), ('port',70000),
                          ('base','/tmp/../etc'), ('base','/opt/path;touch')]:
            with self.assertRaises(ValueError):
                remote.address({**cfg,key:value})

    def test_put_before_render(self):
        import remote
        profile=self.root/'private.json'
        worker.write(profile,dict(host='example.org',base='/opt/films',script='/opt/scripts/film.py'))
        work=self.root/'film_test'
        work.mkdir()
        worker.write(work/'film.json',self.project)
        with patch.object(remote,'PROFILE',profile), patch.object(subprocess,'run') as run:
            with self.assertRaisesRegex(ValueError,'put'):
                remote.main(work,'render','c01')
            run.assert_not_called()
            remote.main(work,'put')
            self.assertEqual(run.call_args.kwargs['input'], (work/'film.json').read_bytes())
            self.assertNotIn('private.json',str(run.call_args))
            remote.main(work,'queue','c01')
            self.assertIn('sha256sum',run.call_args.args[0][-1])
            self.project['title']='modified'
            worker.write(work/'film.json',self.project)
            with self.assertRaisesRegex(ValueError,'put'):
                remote.main(work,'images','yan')

    def test_locked_host_profile(self):
        import remote
        with self.assertRaisesRegex(ValueError,'Use an SSH alias'):
            remote.address(dict(host='-F/etc/config',base='/tmp'))

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'requires FFmpeg')
class Timing(Project):
    def test_middle_setup_frame_bounds(self):
        src = self.root/'native.mp4'
        part = self.root/'out.mov'
        review.run('-f','lavfi','-i','testsrc2=size=224x128:rate=24','-f','lavfi',
                   '-i','anullsrc=r=48000:cl=mono','-t','1','-c:v','libx264','-c:a','aac',src)
        frames=cut.prepare_part(self.root,dict(start=.125,end=.875,crop=[8,16,0,0,112,64]),224,128,part)
        self.assertEqual(frames,18)
        def pixels(media, vf):
            return subprocess.check_output(['ffmpeg','-loglevel','error','-i',str(media),'-vf',
                vf+',scale=56:32','-pix_fmt','gray','-f','rawvideo','-'])
        wide=pixels(src,'null')
        zoom=pixels(src,'crop=112:64:0:0')
        result=pixels(part,'null')
        for frame in [7,8,15,16]:
            def block(buf,n):
                return buf[n*1792:(n+1)*1792]
            def distance(original):
                return sum(abs(x-y) for x,y in zip(block(result,frame-3),block(original,frame)))
            self.assertEqual(distance(zoom)<distance(wide),8<=frame<16)
