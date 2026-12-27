"""Exercise both old byte contracts and evidence-guided multi-view routing."""
from copy import deepcopy
from pathlib import Path
import tempfile
import json
import os
import shutil
import unittest
from unittest.mock import patch

from test_harness import Project, HARNESS
from direct import compile_clip,bind
import board, direct, inventory, kit, worker, sources, prepare, film


class Assets(Project):
    def link(self,owner='yan',k='portrait',view='portrait',**fields):
        parent=self.project['assets'][owner]
        row=dict(kind=parent['kind'],look=parent['look'],prompt='new '+k,
                 seed=parent['seed'],of=owner,parents=[owner],view=view)
        row.update(fields)
        self.project['assets'][k]=row
        self.save()
        return row

    def write_asset(self,k):
        d,spec=sources.image_spec(self.root,self.project['assets'],k,verify=True)
        d.mkdir(exist_ok=True,parents=True)
        path=d/'generated.png'
        path.write_bytes(worker.fingerprint(spec).encode())
        worker.write(d/'request.json',spec)
        worker.write(d/'receipt.json',dict(request_sha256=worker.fingerprint(spec),sha256=worker.digest(path)))
        return d,spec

    def test_kit_readonly_then_apply_and_resume(self):
        p=self.root/'film.json'
        first=worker.load(p)
        preview=json.loads(self.cli('kit','yan','shop').stdout)
        self.assertFalse(preview['applied'])
        self.assertEqual(worker.load(p),first)
        self.assertIn('shop_reverse',preview['added'])
        self.assertIn('yan_portrait',preview['added'])
        self.assertEqual(self.cli('kit','yan','shop','--apply').returncode,0)
        assets=worker.load(p)['assets']
        self.assertEqual(assets['yan_profile']['parents'],['yan_full'])
        self.assertEqual(assets['yan_back']['parents'],['yan_full'])
        self.assertNotEqual(assets['yan_profile']['seed'],assets['yan_back']['seed'])
        self.assertEqual(worker.load(next((self.root/'.edits').glob('*.json'))),first)
        self.assertFalse(json.loads(self.cli('kit','yan','--apply').stdout)['applied'])
        self.assertEqual(self.cli('plan').returncode,0)
        self.assertIn('yan_back',(self.root/'board.html').read_text())

    def test_invalid_dag_and_stale_source(self):
        self.write_asset('yan')
        self.write_asset('shop')
        a=self.link()
        folder,req=self.write_asset('portrait')
        self.assertNotEqual(req['seed'],a['seed'])
        self.assertEqual(req['seed'],sources.image_spec(self.root,self.project['assets'],'portrait')[1]['seed'])
        self.clip['shots'][0]['refs']={'yan':'portrait'}
        self.bind()
        Path(req['parent_images'][0]['path']).write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'Changed input'):self.bind()
        a['parents']=['portrait']
        with self.assertRaisesRegex(ValueError,'Circular'):self.plan()
        a['parents']=['yan','yan']
        with self.assertRaisesRegex(ValueError,'distinct'):self.plan()

    def test_ssh_provenance_ignores_only_path(self):
        self.write_asset('yan')
        self.write_asset('shop')
        self.link()
        d,spec=self.write_asset('portrait')
        self.clip['shots'][0]['refs']={'yan':'portrait'}
        spec['parent_images'][0]['path']='/example/trusted-origin.png'
        r=worker.load(d/'receipt.json')
        def replace():
            worker.write(d/'request.json',spec)
            worker.write(d/'receipt.json',dict(r,request_sha256=worker.fingerprint(spec)))
        replace()
        self.bind()
        spec['parent_images'][0]['sha256']='0'*64
        replace()
        with self.assertRaisesRegex(ValueError,'differ'): self.bind()

    def test_fresh_images_have_linked_bytes_and_distinct_seeds(self):
        self.write_asset('yan')
        self.link()
        self.link('yan','reverse','back',parents=['portrait'])
        with patch.object(worker,'runtime',return_value={}),patch.object(worker,'execute') as go:
            def make(kind,cfg,gpu,folder,req,check):
                self.write_asset(folder.name.split('-')[0])
            go.side_effect=make
            worker.images(self.root,['reverse','portrait'],0)
        self.assertEqual(go.call_count,2)
        a,b=[k.args[4] for k in go.call_args_list]
        self.assertNotEqual(a['seed'],b['seed'])
        self.assertEqual(b['parent_images'][0]['sha256'],worker.digest(Path(b['parent_images'][0]['path'])))

    def test_one_identity_and_frame_only(self):
        self.write_asset('yan')
        self.write_asset('shop')
        self.link()
        self.write_asset('portrait')
        a=self.project['assets']
        a['door']=dict(kind='frame',look='hand on a brass bell',seed=100,prompt='door',parents=['shop','yan'])
        self.write_asset('door')
        q=self.clip['shots']
        q[0].update(refs={'yan':['portrait','yan']},cut_on='@yan gets close')
        q[1].update(frame={'image':'door','use':'entry'},land_on='the bell striking',fx='A single click')
        plan=self.plan()
        self.assertEqual(plan['images'],['portrait','yan','shop','door'])
        self.assertEqual(plan['prompt'].count('<Subject 1> is'),1)
        self.assertNotIn('<Subject 3>',plan['prompt'])
        self.assertIn('<Picture 4> is the framing reference',plan['prompt'])
        self.assertIn('Cut as <Subject 1> gets close.',plan['prompt'])
        self.assertEqual(len(self.bind()['conditions']),4)
        self.assertEqual(plan['prompt'].count('师傅，车我明天再来取吧。'),1)
        for bad in ['shop','door']:
            q[0]['refs']['yan']=bad
            with self.assertRaisesRegex(ValueError,'cannot represent'):self.plan()
        q[0]['refs']={'yan':'portrait'}
        a['portrait']['review_only']=True
        with self.assertRaisesRegex(ValueError,'cannot represent'):self.plan()

    def test_shot_may_require_avoiding_another_character(self):
        self.write_asset('yan')
        self.write_asset('shop')
        self.link()
        d,spec=self.write_asset('portrait')
        inventory.mark(self.root,self.project,'yan','full',['yan','child'],'child','','keep','')
        inventory.mark(self.root,self.project,'portrait','portrait',['yan'],'empty','','keep','')
        q=self.clip['shots'][0]
        q['want']={'yan':{'view':'portrait','hands':'empty','avoid':['child']}}
        self.save()
        before=self.plan()
        report=inventory.assets_report(self.root,self.project,'c01')
        self.assertEqual(report['choices'][0]['choice'],'portrait')
        self.assertEqual(before,self.plan())
        self.assertTrue(inventory.assets_report(self.root,self.project,'c01',True)['applied'])
        self.project=worker.load(self.root/'film.json')
        self.clip=self.project['clips'][0]
        plan=self.plan()
        self.assertEqual(plan['pins']['portrait'],worker.digest(d/'generated.png'))
        self.bind()
        path=d/'generated.png'
        path.write_bytes(b'changed')
        info=worker.load(d/'receipt.json')
        worker.write(d/'receipt.json',dict(info,sha256=worker.digest(path)))
        with self.assertRaisesRegex(ValueError,'repinning'):self.bind()
        item=inventory.inventory(self.root,self.project)['portrait']
        self.assertEqual(item['status'],'changed')
        report=inventory.assets_report(self.root,self.project,'c01')
        self.assertIsNone(report['choices'][0]['choice'])

    def test_best_option_does_not_commit_wrong_angle_or_state(self):
        self.write_asset('yan')
        inventory.mark(self.root,self.project,'yan','full',['yan'],'empty','blue','keep','catalog')
        rows=inventory.inventory(self.root,self.project)
        self.assertEqual(inventory.choose(rows,'yan','portrait'),('yan','check_angle'))
        self.assertEqual(inventory.choose(rows,'yan',{'state':'orange'}),(None,'no_checked_match'))

    def test_speech_and_pe_contain_only_intended_content(self):
        self.clip.update(setup='Read me by accident.',pe=True)
        q=self.clip['shots'][0]
        q['view']='The door of @shop swings back.'
        q['offscreen']=['yan']
        self.clip['shots'][2]['view']='Water on the shutter of @shop.'
        self.project['voice_bank']={'yan':dict(default='regular',call='calling')}
        self.clip['voice_style']={'yan':'call'}
        self.attach()
        self.voice('yan','calling')
        self.voice('yan','regular')
        self.assertEqual(self.plan()['images'],['shop'])
        answer=self.bind()
        self.assertIn('Offscreen voice (S1)',answer['prompt'])
        self.assertIn('calling',answer['conditions'][1]['uri'])
        self.assertNotIn('Read me',answer['prompt'])
        q['view']='@yan enters.'
        with self.assertRaisesRegex(ValueError,'offscreen'):self.plan()
        q.pop('offscreen')
        self.clip['voice_style']={'yan':'unknown'}
        self.assertEqual(self.plan()['voices']['yan'],'regular')
        self.assertTrue(self.plan()['warnings'])
        self.clip['voices']={'yan':'calling'}
        self.assertEqual(self.plan()['voices']['yan'],'calling')
        self.assertIn("override",self.plan()['warnings'][0])

    def test_unused_tone_does_not_rewrite_history(self):
        self.attach()
        original=self.bind()
        self.project['voice_bank']={'yan':{'other':'custom'}}
        self.assertEqual(self.bind(),original)
        self.clip['voices']={'yan':'custom'}
        self.voice('yan','custom')
        before=self.plan()
        self.clip['voice_style']={'yan':'other'}
        after=self.plan()
        self.assertNotEqual(before,after)
        self.assertTrue(prepare.same_binding(after,before))

    def test_excess_voice_budget_caught_before_worker(self):
        self.attach()
        self.voice('yan','custom')
        self.clip['voices']={'yan':'custom'}
        p=self.root/'voices/custom/receipt.json'
        worker.write(p,dict(worker.load(p),start=0,end=23))
        with self.assertRaisesRegex(ValueError,'sample'):self.bind()

    def test_ranked_routing_never_drops_manual_refs(self):
        self.write_asset('yan')
        self.write_asset('shop')
        self.link()
        self.write_asset('portrait')
        inventory.mark(self.root,self.project,'portrait','portrait',['yan'],'empty','','keep','')
        self.clip['shots'][0].update(want={'yan':'portrait'},refs={'yan':'yan'})
        self.save()
        self.assertFalse(inventory.assets_report(self.root,self.project,'c01',True)['applied'])
        self.assertEqual(self.project,worker.load(self.root/'film.json'))

    def test_invalid_cue(self):
        self.clip['shots'][1]['land_on']='unexpected <d>voice</d>'
        with self.assertRaises(ValueError):self.plan()

    def test_pin_defaults_without_changing_prompt_and_check_mark_race(self):
        for k in ('yan','shop'):self.write_asset(k)
        def mark(g):
            return inventory.mark(self.root,self.project,'yan','portrait',['yan'],'empty','',g,'')
        mark('keep')
        self.clip['shots'][0]['want']={'yan':'portrait'}
        self.save()
        before=self.bind()
        choose=inventory.choose
        def race(*a):
            value=choose(*a)
            mark('avoid')
            return value
        with patch.object(inventory,'choose',side_effect=race):
            with self.assertRaisesRegex(ValueError,'review changed'):
                inventory.assets_report(self.root,self.project,'c01',True)
        self.assertEqual(worker.load(self.root/'film.json'),self.project)
        mark('keep')
        inventory.assets_report(self.root,self.project,'c01',True)
        f=worker.load(self.root/'film.json')
        after=compile_clip(f,f['clips'][0])
        self.assertTrue(after['pins']['yan'])
        self.assertEqual(bind(self.root,f,after),before)

    def test_orphan_without_request_and_reference_change(self):
        d=self.root/'orphan'
        d.mkdir()
        a=d/'native.mp4'
        a.write_bytes(b'old')
        worker.write(d/'worker_status.json',dict(status='completed'))
        with self.assertRaisesRegex(ValueError,'original request'):
            worker.execute('video',{},0,d,dict(seed=2),lambda p:{})
        self.assertFalse((d/'request.json').exists())
        import runpy
        read=runpy.run_path(str(HARNESS/'renderer/scripts/h3_diffsynth_worker.py'))['reference_bytes']
        c={'sha256':worker.digest(a)}
        self.assertEqual(read(a,c).read(),b'old')
        a.write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'changed'):read(a,c)

    def test_rerun_different_mount_same_derived_path(self):
        self.write_asset('yan')
        self.link()
        d,req=self.write_asset('portrait')
        mirror=self.root/'another'
        shutil.copytree(self.root/'images',mirror/'images')
        other,other_req=sources.image_spec(mirror,self.project['assets'],'portrait',verify=True)
        self.assertEqual(other.name,d.name)
        self.assertEqual(req['seed'],other_req['seed'])
        self.assertEqual(sources.verify_image(other,other_req),worker.digest(d/'generated.png'))

    def test_look_inherited_on_the_board(self):
        self.link().pop('look')
        self.save()
        self.assertEqual(self.cli('plan').returncode,0)
        self.assertIn('portrait',(self.root/'board.html').read_text())

    def test_audio_length_must_match_real_bytes(self):
        self.attach()
        self.voice('yan','call')
        self.clip['voices']={'yan':'call'}
        p=self.root/'voices/call/receipt.json'
        worker.write(p,dict(worker.load(p),start=2.18,end=4.18))
        self.bind()
        wav=p.parent/'sample.wav'
        wav.write_bytes(wav.read_bytes()[:8000])
        worker.write(p,dict(worker.load(p),sha256=worker.digest(wav)))
        with self.assertRaisesRegex(ValueError,'Truncated'): self.bind()
        self.assertEqual(inventory.voice_rows(self.root,self.project)['yan'][0]['status'],'verify')
    def test_frame_inputs_follow_the_shot_and_do_not_bind_automatically(self):
        self.link()
        q=self.clip['shots'][0]
        q['refs']={'yan':'portrait'}
        self.save()
        req=self.plan()
        args=('frame','c01','1','stop','--pose','门铃放在台上。','--look','brass bell on counter')
        v=json.loads(self.cli(*args).stdout)
        self.assertEqual(v['asset']['parents'],['portrait','shop'])
        self.assertNotIn('明天',str(v))
        self.assertNotIn('stop',worker.load(self.root/'film.json')['assets'])
        self.assertNotEqual(0,self.cli(*args,'--parents','yan').returncode)
        alt=json.loads(self.cli(*args,'--parents','shop','portrait','--apply').stdout)
        f=worker.load(self.root/'film.json')
        self.assertEqual(alt['asset']['parents'],['shop','portrait'])
        self.assertEqual(req,compile_clip(f,f['clips'][0]))
        self.assertFalse(alt['bound'])
        self.assertNotEqual(0,self.cli(*args,'--apply').returncode)

    def test_explicit_view_conflict_is_seen_by_queue_and_brief(self):
        import batch,handoff
        self.attach()
        self.clip['shots'][0]['want']={'yan':{'hands':'empty'}}
        self.save()
        def accept():
            return batch.manifest(self.root,self.project,['c01'],0,dict(workers=str(HARNESS/'renderer'),video={}))
        def mark(grade,hands):
            inventory.mark(self.root,self.project,'yan','portrait',['yan'],hands,'',grade,'')
        with self.assertRaisesRegex(ValueError,'Review assets'):accept()
        mark('keep','empty')
        inventory.assets_report(self.root,self.project,'c01',True)
        self.project=worker.load(self.root/'film.json')
        self.assertTrue(accept())
        for g,h in [('avoid','empty'),('keep','occupied')]:
            mark(g,h)
            self.assertNotIn('c01',handoff.brief(self.root,self.project)['proposed'])
            with self.assertRaisesRegex(ValueError,'Review assets'):accept()
        mark('keep','empty')
        self.assertTrue(accept())

    def test_effects_do_not_cast_new_people(self):
        q=self.clip['shots'][1]
        q['fx']='@yan knocks at the door.'
        with self.assertRaisesRegex(ValueError,'offscreen'):self.plan()
        q['fx']='A knock outside.'
        q.update(lines=[['yan','等一下。']],offscreen=['yan'])
        self.assertIn('Offscreen voice',self.plan()['prompt'])

    def test_wrong_angle_is_not_issued_a_misleading_label(self):
        self.write_asset('yan')
        self.link()
        self.write_asset('portrait')
        inventory.mark(self.root,self.project,'portrait','back',['yan'],'','','keep','')
        self.assertEqual(inventory.choose(inventory.inventory(self.root,self.project),'yan','back'),
                         ('portrait','review_view_label'))

    def test_completed_batch_attestation_checks_actual_request(self):
        import batch
        self.attach()
        cfg=dict(workers=str(HARNESS/'renderer'),video={})
        spec=batch.manifest(self.root,self.project,['c01'],0,cfg)
        job=self.root/'batches'/worker.fingerprint(spec)[:16]
        worker.write(job/'approved.json',spec)
        old,req,snap,d=film.get_takes(self.root,self.project,self.clip,cfg)
        state=dict(status='finished',saved=['c01'],takes=dict(c01=d.name))
        worker.write(job/'state.json',state)
        worker.write(d/'binding.json',old)
        worker.write(d/'request.json',req)
        native=d/'native.mp4'
        native.write_bytes(b'test')
        worker.write(d/'receipt.json',dict(sha256=worker.digest(native),request_sha256=worker.fingerprint(req)))
        with patch.object(batch,'runtime',return_value=cfg),patch.object(batch.subprocess,'Popen') as spawn:
            batch.launch(self.root,self.project,['c01'],0)
            spawn.assert_not_called()
        req['seed']+=1
        worker.write(d/'request.json',req)
        worker.write(d/'receipt.json',dict(sha256=worker.digest(native),request_sha256=worker.fingerprint(req)))
        with self.assertRaisesRegex(ValueError,'approved batch'):batch.attestation(job,state)
