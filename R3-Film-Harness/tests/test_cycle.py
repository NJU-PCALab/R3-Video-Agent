"""Offline film loop; local renderer stub emits real audio/video containers."""
import json
from unittest.mock import patch
import test_harness as base
import cycle,cut,worker,remote,review


class Cycle(base.OfflineShoot):
    test_inspect_choose_export_revise=None
    test_detached_and_restart=None

    def state(self):
        return worker.load(self.root/'.direction'/'state.json')

    def go(self,*args):
        res=self.cli('cycle',*args)
        self.assertEqual(res.returncode,0,res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_four_and_legacy_guard(self):
        self.go('status')
        self.assertNotEqual(self.cli('cycle','preview',*['c0'+str(n) for n in range(1,6)]).returncode,0)
        self.assertNotEqual(self.cli('cycle','preview','c01','c01').returncode,0)
        for op in ('render','queue'):
            self.assertIn('Managed film',self.cli(op,'c01').stderr)
            with self.assertRaisesRegex(ValueError,'Managed film'):
                remote.main(self.root,op,'c01')

    def test_real_sleep_restart_and_decision(self):
        state=self.go('shoot','--gpu','0','--timeout','0','c01')
        self.assertEqual(state['phase'],'waiting')
        self.assertNotEqual(self.cli('cycle','shoot','--gpu','0','c02').returncode,0)
        r=self.go('resume','--timeout','9')
        self.assertEqual(r['phase'],'review')
        self.assertNotEqual(self.cli('cycle','shoot','--gpu','0','c02').returncode,0)
        d=dict(batch=r['key'],clips={},next='Establish next entrance.',replan={'c02':'Keep sleeve visible.'})
        p=self.root/'review.json'
        worker.write(p,d)
        self.assertNotEqual(self.cli('cycle','decide',str(p)).returncode,0)
        self.assertFalse(cut.selected(self.root))
        d['clips']['c01']=dict(take=r['packet']['c01']['take'],use='keep',picture='bars',sound='silence',decision='keep')
        worker.write(p,d)
        self.assertEqual(self.go('decide',str(p))['phase'],'ready')
        self.assertIn('c01',cut.selected(self.root))
        self.assertIn('actual request',self.cli('cycle','preview','c02').stderr)
        self.project=worker.load(self.root/'film.json')
        self.project['clips'][1]['shots'][0]['camera']='Tight on the red sleeve.'
        self.save()
        self.go('preview','c02')
        self.go('revise','c01','angle','change angle of view')
        self.assertIn('actual request',self.cli('cycle','preview','c01').stderr)
        self.assertTrue((self.root/'.direction'/'review-0001.json').exists())

    def test_no_stale_or_double_commit(self):
        self.go('status')
        state=self.state()
        state.update(phase='committing',token='x',key='x',index=1,review={'next':'continue'},new_due={},
                     actions=[['remember','test',dict(clip='c01')],['checkpoint','continue',dict(clip='c01')]])
        cycle.save(self.root,state)
        cut.record(self.root,'remember','c01','test',decision_id='x-0')
        self.go('resume')
        self.go('resume')
        self.assertEqual(len(cut.history(self.root)),2)

    def test_waiting_remote_never_requeues(self):
        self.go('status')
        state=self.state()
        state.update(phase='waiting',server=True,key='a'*16)
        with patch('remote.main',return_value={state['key']:dict(active=True)}) as call:
            cycle.wait(self.root,state,12)
        self.assertEqual(call.call_args.args[1],'collect')
        self.assertEqual(state['phase'],'waiting')

    def test_foreign_receipt_and_unbound_replan(self):
        self.go('status')
        with self.assertRaisesRegex(ValueError,'Foreign batch'):
            cycle.received(self.root,{'planned':{}},dict(takes={'bad':'abc'}))
        with self.assertRaisesRegex(ValueError,'actual request'):
            cycle.spec(self.root,self.project,['c01'],{'c01':{'old':None,'unbound':worker.fingerprint(self.plan())}})

    def test_case_recall_never_adopts(self):
        import casebook
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            store=Path(temp)
            worker.write(store/'x.json',dict(proof='x',topic='set_return',story='abc',text='do not repeat'))
            self.assertEqual(casebook.lookup(self.project,['c01'],store)[0]['families'],1)
            self.assertNotIn('do not repeat',str(casebook.lookup(self.project,['c01'],store)))
            self.assertFalse(cycle.methods(self.root,self.project,['c01'])['active'])

    def test_incomplete_batch_does_not_select_or_replay(self):
        self.go('status')
        s=self.state()
        s.update(planned={'c01':{}},key='a'*16,token='b'*16,before={})
        cycle.received(self.root,s,{'status':'interrupted'})
        with self.assertRaises(ValueError):
            cycle.decide(self.root,s,self.project,dict(batch=s['key'],clips={},next='reconcile',replan={}))
        self.assertEqual(self.state()['phase'],'review')
        self.assertFalse(cut.selected(self.root))

    def test_managed_projects_block_lower_level_reentry(self):
        import batch
        self.go('status')
        with self.assertRaisesRegex(ValueError,'Managed film'):
            batch.launch(self.root,self.project,['c01'],0)

    def test_null_evidence_is_not_an_approval(self):
        state={'phase':'review','key':'batch','packet':{'c01':{'take':'test'}},'missing':[],'due':{}}
        with self.assertRaisesRegex(ValueError,'Wrong take'):
            cycle.decide(self.root,state,self.project,dict(batch='batch',clips={'c01':dict(take='stale')}))
        self.assertFalse(cut.selected(self.root))

    def test_set_method_rejects_unrelated_rewrite(self):
        import evolve
        old=dict(coverage=[dict(shot=1,refs={'room':['room']}),dict(shot=2,refs={'a':['a']})],
                 images=['room','a'],dialogue=[])
        new=dict(old,coverage=[old['coverage'][0],dict(shot=2,refs={'a':['a'],'room':['room']})])
        f=dict(assets=dict(room={'kind':'set'},a={'kind':'cast'}))
        a=dict(prompt='[Shot 2] At 00:03.000, hard cut to eyes. He looks up.')
        b=dict(prompt=a['prompt'].replace('He looks','Inside <Subject 1>, He looks'))
        self.assertTrue(evolve.matches('setting',f,[old,new],[a,b],['prompt']))
        b['prompt']=b['prompt'].replace('up.','down.')
        self.assertFalse(evolve.matches('setting',f,[old,new],[a,b],['prompt']))

    def test_retention_after_review_and_full_export(self):
        self.go('status')
        state=self.state()
        state['phase']='waiting'
        cycle.save(self.root,state)
        self.assertIn('Pending director',self.cli('export','locked').stderr)
        self.assertNotIn('Pending director',self.cli('export','rough','--partial').stderr)
        self.assertNotEqual(self.cli('cycle','retain','c01','skip decision').returncode,0)

    def test_shoot_cap_before_dispatch(self):
        self.go('status')
        for ids in (['c01','c02','c03','c04','c05'],['c01','c01']):
            with self.assertRaises(ValueError),patch('batch.launch') as render:
                cycle.dispatch(self.root,self.state(),self.project,ids,False,0)
            render.assert_not_called()
        with patch('remote.main') as call,self.assertRaisesRegex(ValueError,'Run put'):
            cycle.dispatch(self.root,self.state(),self.project,['c01'],True,0)
        call.assert_not_called()
        self.assertEqual(self.state()['phase'],'ready')

    def test_lost_connection_retries_only_collection(self):
        import subprocess
        key='a'*16
        state=dict(phase='waiting',server=True,key=key)
        failure=subprocess.CalledProcessError(255,['ssh'])
        with patch('remote.main',side_effect=[failure,{key:{'active':True}}]) as op,patch('cycle.time.sleep'):
            cycle.wait(self.root,state,300)
            self.assertEqual([c.args[1:3] for c in op.call_args_list],[('collect',key)]*2)
        with patch('remote.main',side_effect=ValueError('wrong receipt')) as op,self.assertRaises(ValueError):
            cycle.wait(self.root,state,300)
        self.assertEqual(op.call_count,1)
