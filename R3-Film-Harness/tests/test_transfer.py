"""Offline diagnostic retrieval: no creative actions or external models."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"skills"/"r3-film"/"scripts"))
import casebook, cycle, transfer
from worker import fingerprint, write, load

class Transfer(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)
        self.store=self.home/'checks'
        self.root=self.home/'film'
        write(self.root/'.direction/family.json',dict(family='now'))
        self.film={'assets':{'room':{'kind':'set'},'cast':{'kind':'cast'}},
                   'clips':[dict(id='x',shots=[dict(view='In @room, @cast waits.'),
                        dict(view='@cast looks screen left.',fx='Two knocks from behind.')]),
                        dict(id='y',shots=[dict(view='A quiet sky.')])]}
        p=patch.object(casebook,'STORE',self.store)
        p.start()
        self.addCleanup(p.stop)

    def sample(self,story='prior',edition='release',topic='set_return',result='fixed',frames=(0,24),kind='set_reanchor'):
        return dict(unsupported=[],story=fingerprint(story),edition=fingerprint(edition),
                    cases=[dict(topic=topic,clip='private',proof=fingerprint([story,topic,edition]),
                    change=kind,frames=list(frames),result=result)])

    def save(self,*a,**kw):
        transfer.commit(self.sample(*a,**kw))

    def read(self):
        return {x['topic']:x for x in casebook.recall(self.root,self.film,['x'])}

    def test_no_unrelated_check_or_prompt_change(self):
        self.save()
        before=fingerprint(self.film)
        self.assertEqual(casebook.recall(self.root,self.film,['y']),[])
        with patch('evolve.inbox',return_value=[]):
            data=cycle.methods(self.root,self.film,['x'])
        self.assertEqual(data['check_only'][0]['inspect_set_binding'],{'x':[2]})
        self.assertEqual(data['active'],[])
        self.assertEqual(before,fingerprint(self.film))
        self.assertNotIn('private',str(data))
        self.assertNotIn('private',next((self.store/'accepted').glob('*.json')).read_text())

    def test_first_story_cannot_vote_for_itself(self):
        self.save('now')
        r=self.read()['set_return']
        self.assertNotIn('other_edits',r)
        self.assertNotIn('review_question',r)

    def test_deduplicate_reexport_and_repeat_family(self):
        a=self.sample()
        transfer.commit(a)
        transfer.commit(dict(a,edition=fingerprint('copy')))
        self.save(edition='other')
        r=self.read()['set_return']
        self.assertEqual(r['other_edits'],{'replacement':2})
        self.assertEqual(r['other_families_with_replacement'],1)
        self.assertNotIn('recurring_changes',r)
        self.save('second','two')
        self.assertEqual(self.read()['set_return']['recurring_changes'],{'set_reanchor':2})

    def test_mixed_or_worse_suppresses_positive_guidance(self):
        self.save()
        self.save('another','two')
        self.save('counter','c',result='mixed',frames=(14,10))
        r=self.read()['set_return']
        self.assertEqual(r['review_priority'],'isolate_side_effects')
        self.assertNotIn('review_question',r)
        self.save('last','d',result='worse',frames=(22,0))
        self.assertTrue(self.read()['set_return']['counterexample'])

    def test_splice_and_unused_do_not_vote(self):
        self.save(frames=(10,8))
        self.save('x','two',frames=(12,0))
        r=self.read()['set_return']
        self.assertEqual(r['other_edits'],{'splice':1,'unused':1})
        self.assertEqual(r['other_families_with_replacement'],0)
        self.assertNotIn('review_question',r)

    def test_tampered_snapshot_and_collision(self):
        self.save()
        p=next((self.store/'accepted').glob('*.json'))
        d=load(p)
        d['cases'][0]['result']='worse'
        write(p,d)
        self.assertFalse(self.read())
        with self.assertRaises(ValueError): self.save()

    def test_corrupt_method_ledger_does_not_hide_diagnostics(self):
        self.save()
        with patch('evolve.inbox',side_effect=ValueError):
            r=cycle.methods(self.root,self.film,['x'])
            self.assertTrue(r['check_only'])
            self.assertIn('warning',r)

    def test_new_topics_without_manual_labels(self):
        s=self.film['clips'][0]['shots']
        s.extend([dict(view='Already dried imprint.'),dict(view='A hand lifts the strip.',
                  story={'in':{'prop':'closed'},'out':{'prop':'opened'}})])
        hits=casebook.cues(self.film,self.film['clips'][0])
        for k,idx in [('eyeline',2),('sound_source',2),('continuity',3),('prop_state',4)]:
            self.assertEqual(hits[k],{idx})

    def test_timeline_includes_omissions_and_retiming(self):
        t=[dict(clip='x',take=k,sha256=k,from_frame=i*10,to_frame_exclusive=i*10+10)
           for i,k in enumerate('abc')]
        report=dict(frames=9,spans=[[0,10,0,6],[20,30,6,9]],
                    plan={'master':dict(sha256='good',timeline=fingerprint(t))})
        reel=dict(timeline=t,sha256='good')
        out=transfer.retained_counts(report,reel)
        self.assertEqual(out,{('x','a','a'):6,('x','c','c'):3})
        t[0]['take']='wrong'
        with self.assertRaises(ValueError): transfer.retained_counts(report,reel)

    def test_write_failure_then_recovery(self):
        d=self.sample()
        write(self.root/'post/ok/review.json',dict(decision='accept',sha256=d['edition']))
        with patch('transfer.extract',return_value=d),patch('transfer.history',return_value=[
                dict(op='remember',topic='set_return',outcome='better')]):
            with patch('transfer.commit',side_effect=PermissionError):
                self.assertEqual(transfer.after_accept(self.root,'ok')['state'],'pending')
            self.assertEqual(transfer.recover(self.root)['ok']['pairs'],1)
            self.assertEqual(transfer.recover(self.root),{})
            self.assertTrue(self.read())

    def test_reanchor_is_descriptive_only(self):
        a=dict(images=['room'],coverage=[dict(refs={'room':[]}),dict(refs={})])
        b=dict(a,coverage=a['coverage'][:1]*2)
        self.assertEqual(transfer.change_type(a,b,['prompt'],self.film['assets']),'set_reanchor')
        self.assertNotEqual(transfer.change_type(a,b,['prompt','seed'],self.film['assets']),'set_reanchor')

    def test_review_target_distinguishes_missing_and_bound_set(self):
        self.save()
        self.film['clips'][0]['shots'][0].update(view='@cast stands at @room.',camera='Close reverse.')
        r=self.read()['set_return']
        self.assertEqual(r['inspect_portrait_background'],{'x':[1]})
        self.assertEqual(r['inspect_set_binding'],{'x':[2]})

    def test_busy_store_never_waits_for_a_shoot(self):
        import fcntl
        self.store.mkdir()
        with (self.store/'.lock').open('a') as writer:
            fcntl.flock(writer,fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError): self.save()
        self.save()
        self.assertTrue(self.read())

    def test_rescue_avoids_figures_of_speech(self):
        for text in ('His heel stops.', 'Light catches his eyes.', 'She catches him peeking.', '接住这句话。'):
            self.assertNotIn('rescue',casebook.cues({},dict(shots=[dict(view=text)])))
        self.assertEqual(casebook.cues({},dict(shots=[dict(view='The shoe stops above the letter.')]))['rescue'],{1})
