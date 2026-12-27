"""Trace evidence across selection changes, changed purposes, and final exports."""
import copy,json,os
from pathlib import Path
from types import SimpleNamespace
import test_harness as fixtures
import events,review,prepare,cut,direct,handoff,worker


class StoryEvidence(fixtures.Project):
    def setUp(self):
        super().setUp()
        self.attach()
        self.clip['shots'][1]['story']=dict(event='bell',change='The brass bell rings')
        self.clip['shots'][2]['story']=dict(event='turn',because=['bell'])
        future=copy.deepcopy(self.clip)
        future['id']='c02'
        future['shots'][1]['story']=dict(event='unlock',because=['turn'])
        future['shots'][2].pop('story')
        self.project['clips'].append(future)
        self.save()
        for c in self.project['clips']:
            self.make(c,'original')
            cut.select(self.root,c['id'],'chosen',omit=[48,72])

    def make(self,c,name):
        f=self.root/'takes'/c['id']/name
        p=direct.compile_clip(self.project,c)
        req=direct.bind(self.root,self.project,p)
        worker.write(f/'binding.json',p)
        worker.write(f/'request.json',req)
        (f/'native.mp4').write_bytes(name.encode())
        worker.write(f/'receipt.json',dict(sha256=worker.digest(f/'native.mp4'),
            request_sha256=worker.fingerprint(req),facts={'video_seconds':9}))
        return f

    def event(self,key,goal,t,result='shown'):
        args=SimpleNamespace(key=key,event=goal,at=t,result=result,note='heard')
        events.witness(self.root,self.project,args)

    def facts(self,**kw):
        return {e['event']:e for e in events.review(self.root,self.project,**kw)}

    def test_screen_time_wins_and_same_time_corrections_work(self):
        for time,v in [(6,'on'),(1,'off')]:
            handoff.observe(self.root,'c01',time,['light='+v])
        self.assertEqual(handoff.brief(self.root,self.project,focus='c01')['observed']['c01']['light'],'on')
        handoff.observe(self.root,'c01',6,['light=dim'])
        self.assertEqual(handoff.brief(self.root,self.project,focus='c01')['observed']['c01']['light'],'dim')
        for bad in (2,2.999,9,float('nan')):
            with self.assertRaises(ValueError): self.event('c01','bell',bad)
        self.assertNotEqual(self.cli('witness','c01','wrong','shown','heard','--at','1').returncode,0)

    def test_readonly_events_are_not_prompt_instructions(self):
        before=self.plan()
        self.assertEqual(self.cli('witness','c01','bell','shown','heard','--at','1').returncode,0)
        self.assertEqual(self.facts()['bell']['check'][0]['why'],'check_order')
        self.event('c01','turn',1.5)
        self.assertNotIn('check',self.facts()['bell'])
        self.assertEqual(self.facts()['turn']['uses'],['c02.2'])
        self.event('c02','unlock',4,'partial')
        self.assertEqual(self.facts()['unlock']['state'],'partial')
        self.assertEqual(len(json.loads(self.cli('story','--actual','--clip','c02').stdout)),2)
        self.assertEqual(handoff.brief(self.root,self.project)['next'],'check_events')
        del self.clip['shots'][1]['story']
        self.assertEqual(before,self.plan())

    def test_earlier_reaction_late_reveal_and_ambiguous(self):
        self.event('c02','bell',3)
        self.event('c01','turn',5)
        self.assertEqual(self.facts()['bell']['check'][0]['why'],'late')
        self.event('c01','bell',4)
        self.event('c01','turn',4.001)
        self.assertEqual(self.facts()['bell']['check'][0]['why'],'late')
        self.event('c02','turn',4)
        self.event('c01','unlock',8)
        self.assertEqual(self.facts()['turn']['check'][0]['why'],'late')
        self.clip['shots'][0]['story']=dict(event='bell')
        self.assertEqual(self.facts()['bell']['state'],'ambiguous')
        with self.assertRaises(ValueError): self.event('c01','bell',5)

    def test_adjudication_lives_on_the_source_version(self):
        self.event('c01','bell',4)
        folder=self.root/'cuts'/'screen'
        folder.mkdir(parents=True)
        (folder/'film.mp4').write_bytes(b'playback')
        timeline=[dict(e,from_frame=192*i,to_frame_exclusive=192*(i+1))
                  for i,e in enumerate(cut.selected(self.root).values())]
        worker.write(folder/'edit.json',dict(sha256=worker.digest(folder/'film.mp4'),
                     timeline=timeline,missing=[],facts=dict(frames=384)))
        self.assertEqual(self.facts(cut='screen')['bell']['cut_frame'],72)
        cut.select(self.root,'c01','removed proof',start=5)
        self.assertEqual(self.facts()['bell']['state'],'recheck')
        self.assertEqual(self.facts(cut='screen')['bell']['state'],'shown')
        self.clip['shots'][1]['story']['change']='Bell falls silently'
        self.assertEqual(self.facts(cut='screen')['bell']['state'],'recheck')
        self.event('c01','bell',5,'missing')
        self.assertEqual(self.facts()['bell']['state'],'missing')
        (self.root/'takes/c01/original/native.mp4').write_bytes(b'changed')
        self.assertEqual(self.facts()['bell']['state'],'unverified')

    def test_prepare_uses_verified_matching_take_and_keeps_choice(self):
        winner=self.root/'takes/c01/original'
        old=self.make(dict(self.clip,seed=4),'old')
        os.utime(old/'request.json',(2000000000,2000000000))
        p=self.plan()
        req=direct.bind(self.root,self.project,p)
        req['conditions'][0]['uri']='file:///remote/render'
        choice=cut.selected(self.root)['c01']
        result,diff=prepare.comparison(self.root,p,req,choice)
        self.assertEqual(result['matching'],['original'])
        self.assertEqual(result['baseline'],'original')
        self.assertEqual(diff,'')
        result,diff=prepare.comparison(self.root,p,req,choice,'old')
        self.assertIn('sent/old',diff)
        self.assertEqual(result['matching'],['original'])
        self.assertEqual(result['changed'],['seed'])
        (winner/'native.mp4').write_bytes(b'changed')
        result,_=prepare.comparison(self.root,p,req,choice)
        self.assertEqual(result['unverified'],['original'])
        self.assertNotEqual(self.cli('prepare','c01','--against','original').returncode,0)
        self.make(dict(self.clip,seed=99),'unselected')
        result,diff=prepare.comparison(self.root,p,req,choice)
        self.assertEqual(result['choose_baseline'],['old','unselected'])
        self.assertIsNone(result['baseline'])
        self.assertEqual(cut.selected(self.root)['c01'],choice)
