"""Isolated policy fixtures. Media bytes stand in for native hashes, never aesthetic judgments."""
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_harness as fixtures
import cut, evolve, handoff, worker


@unittest.skipUnless(os.name=='posix','POSIX private file permissions')
class Evolution(fixtures.Project):
    def setUp(self):
        super().setUp()
        self.home=self.root
        self.registry=self.home/'.config/r3-film/methods.json'
        self.topic='private_topic'
        self.template=self.project
        for context in (patch.dict(os.environ,HOME=str(self.home)),patch.object(evolve,'DEFAULT',self.registry)):
            context.start()
            self.addCleanup(context.stop)

    def run_method(self,*args,fail=False,by='human'):
        opts=['--reviewed-by',by] if args[0] not in ('list','history','inbox') and by else []
        output=io.StringIO()
        with patch.object(sys,'argv',[evolve.__file__,*map(str,args),*opts]), contextlib.redirect_stdout(output):
            if fail:
                with self.assertRaises(SystemExit),contextlib.redirect_stderr(io.StringIO()): evolve.cli()
                return
            evolve.cli()
        return json.loads(output.getvalue())

    def start(self,name,story=None,title=None,content=None,action='sound',media=None):
        self.root=self.home/name
        self.project=copy.deepcopy(self.template)
        self.project['title']=title or 'title '+name
        self.clip=self.project['clips'][0]
        self.clip.update(topics=[self.topic],beat='secret beat '+(story or name),setup='Direction '+(content or name))
        self.clip['shots'][0]['view']+=' Fixture '+(content or name)+'.'
        if action=='timing':
            self.project['assets']['lin']=dict(self.project['assets']['yan'],seed=86)
            self.clip['shots'][1].update(view='@lin nods in @shop.',lines=[['lin','明天。']])
        if action=='variant':
            self.project['assets']['yan_full']=dict(self.project['assets']['yan'],seed=36,of='yan',view='full')
            self.project['assets']['yan_alt']=dict(self.project['assets']['yan_full'],seed=37)
            self.clip['pe']=True
        if action=='framing':
            self.project['assets']['layout']=dict(self.project['assets']['shop'],kind='frame',look='Shop on the left',seed=38)
            self.clip.update(pe=True,voices={'yan':'studio'})
            self.voice('yan','studio')
        self.attach()
        if action=='variant': self.portrait('yan_full')
        self.take('before',media)

    def portrait(self,key):
        folder=worker.image_dir(self.root,key,self.project['assets'][key])
        sha=worker.digest(folder/'generated.png')
        for shot in self.clip['shots']:
            if '@yan' in shot['view']: shot.update(refs={'yan':key},pins={key:sha})

    def frame(self,i=-1,use='composition'):
        path=worker.image_dir(self.root,'layout',self.project['assets']['layout'])/'generated.png'
        self.clip['shots'][i].update(frame=dict(image='layout',use=use),pins={'layout':worker.digest(path)})

    def take(self,key,media=None):
        self.save()
        folder=self.root/'takes/c01'/key
        worker.write(folder/'binding.json',self.plan())
        req=self.bind()
        worker.write(folder/'request.json',req)
        file=folder/'native.mp4'
        file.write_bytes(((media or self.root.name)+key).encode())
        worker.write(folder/'receipt.json',dict(sha256=worker.digest(file),request_sha256=worker.fingerprint(req),
                                               facts=dict(video_seconds=9)))

    def finish(self,outcome='better',selection='after',action='sound',content=None):
        if action=='sound':
            self.clip['setup']='Bell '+(content or self.root.name)
        elif action=='staging':
            asset=worker.image_dir(self.root,'yan',self.project['assets']['yan'])
            image=asset/'generated.png'
            image.write_bytes(b'empty hands')
            worker.write(asset/'receipt.json',dict(sha256=worker.digest(image)))
        elif action=='timing':
            self.clip['shots'][0]['s']=3
            self.clip['shots'][1]['s']=3
        self.take('after')
        handoff.lesson(self.root,'c01/before','c01/after',self.topic,outcome,'UNTRUSTED words')
        if selection: cut.select(self.root,'c01/'+selection,'UNTRUSTED selection')

    def record(self,family=None,action='sound',**kw):
        return self.run_method('record',self.root,self.topic,action,'--family',family or self.root.name,**kw)

    def train(self):
        for name in ('alpha','beta'):
            self.start(name)
            self.finish()
            method=self.record()[0]
        self.assertEqual(method['films'],2)
        return method['method']

    def trial(self,key,**kw):
        return self.run_method('trial',key,self.root,'c01','--family',self.root.name,**kw)

    def hints(self):
        return evolve.suggestions(self.project,['c01'])

    def test_lifecycle_private_read_only_and_rollback(self):
        self.assertFalse(self.hints())
        self.assertEqual(self.run_method('list'),[])
        self.assertFalse(self.registry.parent.exists())
        key=self.train()
        self.run_method('adopt',key,fail=True)
        self.run_method('propose',key,by=None,fail=True)
        self.run_method('propose',key,by='codex')
        self.start('gamma')
        self.trial(key)
        self.run_method('adopt',key,fail=True)
        self.finish()
        self.assertEqual(self.record()[0]['status'],'validated')
        self.assertFalse(self.hints())
        self.run_method('adopt',key)
        self.start('delta')
        before=self.registry.read_bytes()
        self.assertEqual(self.hints(),[dict(method=key,action='sound',check=evolve.CHECKS['sound'])])
        result=self.cli('brief','--clip','c01')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['methods'],self.hints())
        external=subprocess.run([sys.executable,'-B',evolve.__file__,'list'],text=True,capture_output=True,timeout=5)
        self.assertEqual(json.loads(external.stdout)[0]['status'],'active')
        self.assertEqual(self.registry.read_bytes(),before)
        self.assertFalse(evolve.suggestions(self.project,['elsewhere']))
        self.clip['pe']=True
        self.assertFalse(self.hints())
        del self.clip['pe']
        self.clip['shots'][0].pop('lines')
        self.assertFalse(self.hints())
        self.clip['shots'][0]=self.template['clips'][0]['shots'][0]
        self.clip['topics']=['different']
        self.assertFalse(self.hints())
        for private in (self.topic,'UNTRUSTED','secret beat','Direction','title alpha','alpha',str(self.home)):
            self.assertNotIn(private.encode(),before)
        self.assertEqual(self.registry.stat().st_mode & 0o777,0o600)
        self.run_method('rollback',key)
        self.clip['topics']=[self.topic]
        self.assertFalse(self.hints())
        self.run_method('adopt',key,fail=True)
        self.assertEqual([e['op'] for e in self.run_method('history',key)],
                         ['record','record','propose','trial','validate','adopt','rollback'])

    def test_identical_description_cannot_swap_roles(self):
        self.start('renamed')
        self.project['assets']['yan_portrait']=dict(self.project['assets']['yan'],seed=550)
        for shot in self.clip['shots']:
            shot['view']=shot['view'].replace('@yan','@yan_portrait')
            for line in shot.get('lines',[]): line[0]='yan_portrait'
        asset=worker.image_dir(self.root,'yan_portrait',self.project['assets']['yan_portrait'])
        asset.mkdir()
        image=asset/'generated.png'
        image.write_bytes(b'new portrait')
        worker.write(asset/'receipt.json',dict(sha256=worker.digest(image)))
        self.finish(action='renamed')
        self.record(action='staging',fail=True)

    def test_variant_auto_labels_allow_no_other_prompt_change(self):
        for name in ('same','simple','compound'):
            self.start(name,action='variant')
            self.portrait('yan_alt' if name=='same' else 'yan')
            if name=='compound': self.clip['sound']='Water.'
            self.finish(action='variant')
            expected=['conditions'] if name=='same' else ['conditions','prompt']
            self.assertEqual(cut.history(self.root)[0]['changes'],expected)
            self.record(action='staging',fail=name=='compound')
        self.assertEqual(self.run_method('list')[0]['films'],2)

    def test_historical_portrait_loss_survives_board_change_and_selected_retry(self):
        self.template['clips'][0]['shots'][0]['view']='At @shop, @yan turns.'
        self.start('changed-board',action='variant')
        self.portrait('yan')
        self.finish('mixed','before',action='variant')
        def outcomes():
            rows=evolve.evidence(self.root,self.project,'same',self.topic,'staging')
            return [item['outcome'] for item,*_ in rows]
        self.assertEqual(outcomes(),['mixed'])
        self.clip['sound']='Water drips.'
        self.assertEqual(outcomes(),['mixed'])
        self.portrait('yan_full')
        self.take('retry1')
        self.portrait('yan')
        self.take('retry2')
        handoff.lesson(self.root,'c01/retry1','c01/retry2',self.topic,'better','later improvement')
        cut.select(self.root,'c01/retry2','kept')
        self.assertEqual(outcomes(),['mixed','better'])
        result=self.record(action='staging')[0]
        self.assertEqual(result['status'],'blocked')
        self.run_method('propose',result['method'],fail=True)

    def test_portrait_requires_one_verified_subject_definition(self):
        self.start('definition',action='variant')
        before=self.plan()
        self.portrait('yan')
        after=self.plan()
        labels=lambda a,b:evolve.portrait_labels(self.project,a,b,'yan_full','yan')
        self.assertTrue(labels(before,after))
        def duplicate(plan):
            line=plan['prompt'].split('\n')[1]
            return dict(plan,prompt=plan['prompt'].replace(line,line+'\n<Subject 1> is unrelated.'))
        self.assertFalse(labels(duplicate(before),duplicate(after)))
        self.assertFalse(labels(dict(before,images=before['images'][::-1]),after))
        self.assertFalse(labels(before,dict(after,prompt=after['prompt']+' ')))

    def test_frame_uses_last_picture_before_voice_and_keeps_historical_loss(self):
        for name in ('first','second','heldout'):
            self.start(name,action='framing')
            if name=='heldout':
                self.run_method('propose',key)
                self.trial(key)
            self.frame()
            self.finish(action='framing')
            self.assertEqual([c['type'] for c in self.bind()['conditions']],['image']*3+['audio'])
            key=self.record(action='framing')[0]['method']
        self.run_method('adopt',key)
        self.start('unseen',action='framing')
        self.assertEqual(self.hints(),[dict(method=key,action='framing',check=evolve.CHECKS['framing'])])
        self.clip['pe']=False
        self.assertFalse(self.hints())
        self.clip['pe']=True
        self.frame()
        self.assertFalse(self.hints())
        self.finish('worse','before',action='framing')
        self.clip['sound']='Later board change.'
        self.save()
        self.assertEqual(self.record(action='framing')[0]['status'],'suspended')

    def test_frame_excludes_other_interventions_and_broken_asset(self):
        for case in ('entry','exit','twice','sound','seed','insert','damaged'):
            if case=='insert': self.template['clips'][0]['shots'][0]['view']='@yan turns.'
            self.start(case,action='framing')
            self.frame(0 if case=='insert' else -1,case if case in ('entry','exit') else 'composition')
            if case=='twice': self.frame(1)
            if case=='sound': self.clip['sound']='Different ambience.'
            if case=='seed': self.clip['seed']+=1
            self.finish(action='framing')
            if case=='damaged':
                path=worker.image_dir(self.root,'layout',self.project['assets']['layout'])/'generated.png'
                path.write_bytes(b'damaged')
            self.record(action='framing',fail=True)

    def test_frame_matches_only_generated_cues_and_unchanged_inputs(self):
        self.start('strict',action='framing')
        self.frame()
        self.finish('mixed','before',action='framing')
        a,b=[evolve.sample(self.root,'c01',k) for k in ('before','after')]
        def matches(prompt,inputs):
            return evolve.matches('framing',self.project,[a.binding,dict(b.binding,prompt=prompt)],
                                  [a.request,dict(b.request,prompt=prompt,conditions=inputs)],['conditions','prompt'])
        p=b.binding['prompt']
        inputs=b.request['conditions']
        self.assertTrue(matches(p,inputs))
        for text in ('framing reference','blocking and framing','Frame to match'):
            self.assertIn(text,p)
            self.assertFalse(matches(p.replace(text,'changed'),inputs))
        for i in (0,-1):
            edits=copy.deepcopy(inputs)
            edits[i]['sha256']='a'*64
            self.assertFalse(matches(p,edits))
        inputs[-2]['sha256']=inputs[0]['sha256']
        self.assertFalse(matches(p,inputs))

    def test_copies_and_replay(self):
        self.start('alpha')
        self.finish()
        key=self.record()[0]['method']
        before=self.registry.read_bytes()
        self.record()
        self.assertEqual(self.registry.read_bytes(),before)
        for name,options in [('title',dict(title='TITLE--ALPHA')),('story',dict(story='alpha')),
                             ('new-path',dict(media='alpha')),('same-input',dict(content='alpha')),('family',{})]:
            self.start(name,**options)
            self.finish()
            rows=self.record('alpha' if name=='family' else name)
            self.assertEqual(rows[0]['films'],1,name)
        self.run_method('propose',key,fail=True)

    def test_mixed_blocks_even_with_better_and_worse_suspends(self):
        key=self.train()
        self.run_method('propose',key)
        self.start('gamma')
        self.trial(key)
        self.finish()
        self.record()
        self.run_method('adopt',key)
        self.start('delta')
        self.finish('worse','before')
        self.assertTrue(self.hints())
        self.assertEqual(self.record()[0]['status'],'suspended')
        self.assertFalse(self.hints())
        self.run_method('adopt',key,fail=True)
        self.topic='second'
        self.start('epsilon')
        self.finish('mixed',None)
        handoff.lesson(self.root,'c01/before','c01/after',self.topic,'better','looks good')
        cut.select(self.root,'c01/after','retained')
        self.assertEqual(self.record()[1]['status'],'blocked')

    def test_holdout_failure_is_not_erased_by_selected_retry(self):
        key=self.train()
        self.run_method('propose',key)
        self.start('gamma')
        self.trial(key)
        self.finish('mixed','before')
        self.clip['setup']='New test'
        self.take('retry')
        handoff.lesson(self.root,'c01/before','c01/retry',self.topic,'better','later')
        cut.select(self.root,'c01/retry','finally')
        self.assertEqual(self.record()[0]['status'],'blocked')
        self.run_method('adopt',key,fail=True)

    def test_bounded_advice_and_corrupted_active_registry(self):
        topics=['t1','t2','t3']
        for topic in topics:
            self.topic=topic
            for name in ('a','b'):
                self.start(name+topic)
                self.finish()
                key=self.record()[-1]['method']
            self.run_method('propose',key)
            self.start('c'+topic)
            self.trial(key)
            self.finish()
            self.record()
            self.run_method('adopt',key)
        self.start('reader')
        self.clip['topics']=topics
        self.assertEqual(len(self.hints()),2)
        self.assertTrue(all(set(r)=={'method','check','action'} for r in self.hints()))
        log=self.registry.read_bytes()
        self.registry.write_bytes(log.replace(b'human',b'codex',1))
        self.assertFalse(self.hints())
        self.run_method('rollback',key,fail=True)
        self.registry.write_bytes(log+b' '*evolve.LIMIT)
        self.assertFalse(self.hints())

    def test_verify_reject_stale_media_selection_or_changed_request(self):
        self.start('alpha')
        self.finish(selection=None)
        self.record(fail=True)
        cut.select(self.root,'c01/before','kept')
        self.record(fail=True)
        cut.select(self.root,'c01/after','kept')
        self.clip['seed']+=1
        self.save()
        self.record(fail=True)
        self.clip['seed']-=1
        self.save()
        before=self.root/'takes/c01/before'
        (before/'native.mp4').write_bytes(b'tampered')
        self.record(fail=True)
        self.start('beta')
        self.finish()
        worker.write(self.root/'takes/c01/after/request.json',dict(self.bind(),seed=666))
        self.record(fail=True)
        self.start('gamma')
        self.clip['seed']+=1
        self.finish()
        self.record(fail=True)
        self.assertFalse(self.registry.exists())

    def test_holdout_requires_unseen_prospective_result(self):
        key=self.train()
        self.start('gamma')
        self.trial(key,fail=True)
        self.run_method('propose',key)
        self.finish()
        self.trial(key,fail=True)
        self.record()
        self.run_method('adopt',key,fail=True)
        self.start('delta',story='alpha')
        self.trial(key,fail=True)
        self.start('epsilon',title='title beta')
        self.trial(key,fail=True)
        self.start('zeta')
        cut.select(self.root,'c01/before','untouched')
        self.trial(key)
        self.finish()
        p=self.root/'decisions.jsonl'
        p.write_text(p.read_text().replace('untouched','altered'))
        self.record(fail=True)
        self.run_method('adopt',key,fail=True)

    def test_scope_match_and_bad_registry(self):
        for name in ('staging','timing'):
            self.start(name,action=name)
            self.finish(action=name)
            self.record(action='sound',fail=True)
            self.assertEqual(self.record(action=name)[-1]['action'],name)
        data=self.registry.read_bytes()
        self.registry.write_bytes(b'broken')
        self.assertFalse(self.hints())
        self.record(action='timing',fail=True)
        self.assertEqual(self.registry.read_bytes(),b'broken')
        self.registry.write_bytes(data)
        self.registry.chmod(0o644)
        self.run_method('list',fail=True)
        self.registry.chmod(0o600)
        alternate=self.registry.with_suffix('.backup')
        self.registry.rename(alternate)
        self.registry.symlink_to(alternate)
        self.run_method('list',fail=True)
        self.assertFalse(self.hints())

    def test_inbox_is_private_and_observational(self):
        self.start('ferry')
        self.finish(outcome='mixed',selection='before')
        f=self.root
        self.start('lake')
        self.finish()
        out=self.run_method('inbox',self.root,f,self.home/'absent')
        self.assertEqual([r['project'] for r in out],[2,3,1])
        self.assertEqual([r['review'] for r in out],['sound','check_receipts','sound'])
        self.assertNotIn('UNTRUSTED',json.dumps(out))
        self.assertNotIn(str(self.home),json.dumps(out))
        self.assertFalse(self.registry.exists())
        self.record()
        self.assertEqual(self.run_method('inbox',self.root),[])

    def test_own_negative_overrides_active_method(self):
        key=self.train()
        self.run_method('propose',key)
        self.start('gamma')
        self.trial(key)
        self.finish()
        self.record()
        self.run_method('adopt',key)
        self.start('delta')
        self.assertTrue(handoff.brief(self.root,self.project,focus='c01')['methods'])
        self.finish(outcome='mixed',selection='before')
        self.assertNotIn('methods',handoff.brief(self.root,self.project,focus='c01'))
