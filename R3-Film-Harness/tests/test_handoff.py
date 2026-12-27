"""Check evidence and recovery on a fresh offline project."""
import json
import test_harness as fixtures
import cut, prepare, review, worker

class Summary(fixtures.Project):
    def test_wait_crash(self):
        job=self.root/'batches'/'batch01'
        worker.write(job/'state.json',dict(status='working',saved=['c01'],current='c02'))
        t=self.cli('wait','batch01','--timeout','0')
        self.assertEqual(json.loads(t.stdout)['batch01']['status'],'interrupted')
        self.assertNotEqual(self.cli('wait','../escape').returncode,0)
        self.assertNotEqual(self.cli('wait','batch01','--timeout','nan').returncode,0)

    def test_handoff_size_and_dependency_order(self):
        self.attach()
        self.project['clips']=[dict(self.clip,id='k'+str(i)) for i in range(150)]
        self.project['clips'][0]['after']=['k141']
        self.project['clips'][60]['pilot']=True
        self.save()
        result=self.cli('brief','--save')
        data=json.loads(result.stdout)
        self.assertEqual(data['proposed'],['k60','k141','k1','k2'])
        self.assertEqual(data['counts']['hold'],1)
        self.assertLess(len(result.stdout),500)
        p=self.root/'NEXT_SESSION.md'
        p.write_text('manually authored')
        self.assertNotEqual(self.cli('brief','--save').returncode,0)
        self.assertEqual(p.read_text(),'manually authored')

    def test_references_not_paths(self):
        self.attach()
        req=self.bind()
        old=self.root/'old'
        worker.write(old/'request.json',req)
        worker.write(old/'receipt.json',dict(request_sha256=worker.fingerprint(req)))
        req['conditions'][0]['uri']='file:///remote/mock'
        self.assertFalse(prepare.delta(old,prepare.content(req)))
        req['conditions'][0]['sha256']='f'*64
        self.assertEqual(prepare.delta(old,prepare.content(req)),['conditions'])
        self.assertEqual(prepare.delta(old,None),['references_unavailable'])

# Reuse the isolated FFmpeg worker fixture, without rerunning inherited tests.
class Workflow(fixtures.OfflineShoot):
    test_inspect_choose_export_revise=None
    test_detached_and_restart=None

    def check_cli(self,*words):
        r=self.cli(*words)
        self.assertEqual(r.returncode,0,r.stderr)
        return r.stdout

    def test_detached_review_reconnect_and_legacy_evidence(self):
        key=self.check_cli('queue','--screen','c01','c02').split()[1]
        state=json.loads(self.check_cli('wait',key,'--timeout','0'))[key]
        self.assertTrue(state['active'])
        t=self.check_cli('wait',key,'--timeout','10')
        state=json.loads(t)[key]
        self.assertEqual(state['saved'],['c01','c02'])
        self.assertEqual(state['checks']['c01'][0],'review')
        self.assertIn('missing_asr',state['checks']['c01'])
        self.assertEqual(t,self.check_cli('wait',key,'--timeout','0'))
        folder=review.resolve(self.root,'c01')[0]
        self.assertEqual(folder.name,state['takes']['c01'])
        e=folder/'evidence.json'
        worker.write(e,dict(worker.load(e),text='existing observation',vad=[]))
        self.check_cli('inspect','c01')
        self.assertEqual(worker.load(e)['text'],'existing observation')
        worker.write(e,dict(worker.load(e),video_sha256='wrong'))
        self.check_cli('inspect','c01')
        self.assertNotIn('text',worker.load(e))
        self.assertEqual((folder/'runs').read_text(),'1')

    def test_optional_worker_down(self):
        cfg=worker.load(self.root/'runtime.json')
        cfg['speech']=dict(asr_python='/no-such/asr',asr_model_path='/no-such/model')
        worker.write(self.root/'runtime.json',cfg)
        k=self.check_cli('queue','--screen','c01','c02').split()[1]
        state=json.loads(self.check_cli('wait',k,'--timeout','10'))[k]
        self.assertEqual(state['saved'],['c01','c02'])
        self.assertIn('inspection_failed',state['checks']['c01'])
        self.check_cli('render','c01')
        folder=review.resolve(self.root,'c01')[0]
        self.assertEqual((folder/'runs').read_text(),'1')
        self.assertTrue((folder/'frames.jpg').exists())

    def test_replan_tied_to_retained_observation(self):
        self.clip['needs']={'c02':{'door':'open'}}
        self.save()
        self.check_cli('render','c02')
        self.check_cli('select','c02','verified')
        b=lambda:json.loads(self.check_cli('brief'))
        self.assertNotIn('c01',b()['proposed'])
        self.check_cli('observe','c02','door=closed','--at','.75')
        self.assertNotIn('c01',b()['proposed'])
        self.check_cli('observe','c02','door=open','--at','.75')
        self.assertIn('c01',b()['proposed'])
        self.assertEqual(json.loads(self.check_cli('brief','--clip','c02'))['affected'],['c01'])
        self.check_cli('select','c02','cut','--omit-frames','7','26')
        self.assertNotIn('c01',b()['proposed'])
        self.assertNotEqual(self.cli('observe','c02','door=open','--at','.75').returncode,0)
        self.check_cli('render','c01')
        self.check_cli('select','c01','present')
        a=json.loads(self.check_cli('seam','c01','c02','--seconds','.5'))
        self.assertEqual(a['join_seconds'],.5)
        self.assertEqual(fixtures.film.avcheck(self.root/a['preview'])['frames'],24)
        self.assertFalse((self.root/'cuts').exists())

    def test_revision_and_lesson(self):
        self.check_cli('render','c01')
        old=review.resolve(self.root,'c01')[0]
        self.clip['seed']+=1
        self.save()
        self.assertEqual(json.loads(self.check_cli('brief'))['counts']['changed'],1)
        # A changed seed with identical bytes is not evidence of improvement.
        self.check_cli('render','c01')
        new=next(p for p in old.parent.iterdir() if p!=old)
        key1='c01/'+old.name
        key2='c01/'+new.name
        self.assertNotEqual(self.cli('lesson',key1,key2,'wind','no diff','--outcome','better').returncode,0)
        media=new/'native.mp4'
        review.run('-i',self.src,'-vf','hflip',media)
        worker.write(new/'receipt.json',dict(worker.load(new/'receipt.json'),sha256=worker.digest(media)))
        self.check_cli('lesson',key1,key2,'wind','mixed result','--outcome','mixed')
        self.project['clips'][1]['topics']=['wind']
        self.save()
        note=json.loads(self.check_cli('brief','--clip','c02'))['notes'][0]
        self.assertEqual(note['changes'],['seed'])
        self.assertEqual(note['outcome'],'mixed')
        self.check_cli('select',key2,'chosen')
        first=self.plan()['images'][0]
        self.project['assets'][first]['seed']+=1
        self.save()
        self.assertEqual(json.loads(self.check_cli('brief','--clip','c01'))['clip']['status'],'changed')
        self.assertEqual(cut.selected(self.root)['c01']['take'],new.name)


class Controls(fixtures.Project):
    def test_advisory_checks(self):
        from triage import assess
        b=dict(prompt='[Shot 1] Close.',dialogue=[[1,'speaker','明天我四十五岁。']])
        e=dict(text='明天我45岁',vad=[dict(start=1,end=2)],possible_cuts=[])
        self.assertEqual(assess(b,e)['priority'],'sample')
        for changes in (dict(text='昨天我45岁'),dict(text='明天我46岁'),
                        dict(vad=[dict(start=4,end=2)]),
                        dict(planned_words=[[1,'other','明天我四十五岁。']])):
            self.assertEqual(assess(b,dict(e,**changes))['priority'],'review')

    def test_batch_proof_rejects_subset_and_wrong_take(self):
        import batch
        self.attach()
        spec=batch.manifest(self.root,self.project,['c01'],0,dict(workers=str(fixtures.HARNESS/'renderer'),video={}))
        job=self.root/'batches'/worker.fingerprint(spec)[:16]
        worker.write(job/'approved.json',spec)
        with self.assertRaises(ValueError):
            batch.attestation(job,dict(status='finished',saved=[],takes={}))
        with self.assertRaises(ValueError):
            batch.attestation(job,dict(status='finished',saved=['c01'],takes={'c01':'0'*16}))

    def test_uncertain_submission_not_proposed(self):
        import remote, subprocess, handoff
        from unittest.mock import patch
        self.attach()
        folder=self.root/'work'
        folder.mkdir()
        worker.write(folder/'film.json',self.project)
        worker.write(folder/'.uploaded.json',dict(sha=worker.digest(folder/'film.json')))
        p=self.root/'profile'
        worker.write(p,dict(host='test',base='/data',script='/data/main'))
        with patch.object(remote,'PROFILE',p),patch.object(subprocess,'run',side_effect=OSError):
            with self.assertRaises(OSError):remote.main(folder,'queue','--screen','c01')
        import shutil
        shutil.copytree(self.root/'images',folder/'images')
        data=handoff.brief(folder,self.project)
        self.assertTrue(data['reconcile_batches'][0].startswith('submission-'))
        self.assertFalse(data['proposed'])

    def test_display_cache_does_not_leak_into_request(self):
        self.attach()
        cache={}
        original=self.bind()
        import direct
        self.assertEqual(direct.bind(self.root,self.project,self.plan(),display_cache=cache),original)
        self.assertTrue(cache)
        asset=self.plan()['images'][0]
        folder=worker.image_dir(self.root,asset,self.project['assets'][asset])
        (folder/'generated.png').write_bytes(b'bad')
        with self.assertRaises(ValueError):self.bind()
        self.assertIsNone(prepare.target(self.root,self.project,self.plan(),cache))
