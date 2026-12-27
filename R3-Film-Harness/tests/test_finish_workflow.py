"""Local shots and production commands only. No model, network or registry writes."""
import importlib.util
import json
import unittest
from unittest.mock import patch

import test_harness as fixtures
import casebook, cut, post, review, worker
from conform import tracks_for


class Finished(unittest.TestCase):
    def test_do_not_sample_away_the_only_protected_frame(self):
        idx=dict(frames=12,voice=[],chapters=[])
        plan=dict(speed=1.5,rates=[],omit=[],protect=[[1,2]],extra_voice=[])
        with self.assertRaisesRegex(ValueError,'protected action'):
            post.compile_edits(idx,plan)
        plan['rates']=[[0,3,'native']]
        self.assertIn(1,post.retained(post.compile_edits(idx,plan)[0]))

    def test_invalid_assembly_never_reinstates_omitted_frames(self):
        clip=dict(id='a')
        log=[dict(op='select',clip='a',take='b',start=0,end=2,omit=[12,24])]
        film=dict(clips=[clip])
        for part in [['unseen',0,5],['b',10,14],['b',-1,2],['b',24,49],['b',1.1,2]]:
            with self.subTest(part=part),self.assertRaises(ValueError):
                tracks_for(None,film,{'a':dict(why='join',parts=[part])},log)


class Project(fixtures.OfflineShoot):
    test_inspect_choose_export_revise=None
    test_detached_and_restart=None

    def ok(self,*args):
        result=self.cli(*args)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout

    def test_preview_marks_dependencies_without_scheduling(self):
        self.project['clips'][1]['needs']={'c01':{'object':'open'}}
        self.save()
        preview=json.loads(self.ok('cycle','preview','c01','c02'))
        self.assertFalse(preview['family_registered'])
        self.assertEqual(preview['review_first'],{'c02':['c01']})
        self.assertFalse((self.root/'takes').exists())

    def test_existing_diagnostic_can_be_read_without_writing(self):
        self.ok('render','c01')
        args=(self.root,'handoff',['c01'],'observed','sample',self.root.parent/(self.root.name+'-checks'))
        import shutil
        self.addCleanup(shutil.rmtree,args[-1],ignore_errors=True)
        proof=casebook.mark(*args)
        with patch('casebook.write',side_effect=AssertionError):
            self.assertEqual(casebook.mark(*args),proof)

    @unittest.skipUnless(importlib.util.find_spec('numpy'),'Optional post runtime')
    def test_real_edits_reconnect_trace_and_final_audit(self):
        # The normal offline worker is silent. Add a test tone for loudness measurement.
        clip=self.root/'tone.mp4'
        review.run('-i',self.src,'-f','lavfi','-i','sine=frequency=445:duration=2:sample_rate=48000',
                   '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac',clip)
        clip.replace(self.src)
        self.ok('render','c01','c02')
        self.ok('select','c01','old')
        self.ok('select','c02','tail','--omit-frames','12','18')
        first=cut.selected(self.root)['c01']['take']
        self.clip['seed']+=1
        self.save()
        self.ok('render','c01')
        new=next(p.name for p in (self.root/'takes/c01').iterdir() if p.name!=first)
        self.ok('select','c01/'+new,'new')
        path=self.root/'splices.json'
        worker.write(path,dict(c01=dict(why='join reaction',parts=[[new,2,22],[first,20,48]])))
        cmd=('export','composite','--splices',str(path))
        self.assertNotEqual(self.cli(*cmd,'--partial').returncode,0)
        before=cut.history(self.root)
        result=json.loads(self.ok(*cmd))
        self.assertEqual((result['frames'],result['parts']),(90,3))
        self.assertEqual(before,cut.history(self.root))
        self.assertNotEqual(self.cli(*cmd).returncode,0)
        self.ok('post','plan','editions/composite','fine','--speed','1')
        self.ok('post','render','fine')
        self.assertEqual(json.loads(self.ok('post','trace','fine','19'))['take'],new)
        self.assertEqual(json.loads(self.ok('post','trace','fine','20'))['take'],first)
        self.assertNotIn('accepted_post',json.loads(self.ok('brief')))
        self.ok('post','inspect','fine')
        self.ok('post','review','fine','accept','--picture','chart','--sound','fixture','--pacing','held')
        self.ok('post','deliver','fine','clean')
        result=json.loads(self.ok('post','check','fine','--release','clean'))
        self.assertEqual(result['composite'],['c01'])
        self.assertGreater(result['requests']['verified_slots'],0)
        self.assertEqual(result['requests']['attention'],[])
        self.assertTrue(result['requests']['board_order_matches'])
        import delivery
        ref=next((self.root/'images').glob('*/generated.png'))
        ref.write_bytes(b'changed')
        self.assertTrue(delivery.request_audit(self.root,{'c01':{first}})['attention'])
        self.assertEqual(result['release']['scan']['decoded'],90)
        self.assertEqual(json.loads(self.ok('brief'))['next'],'post check fine')
        self.ok('plan')
        self.assertIn('post/fine/result/film.mp4',(self.root/'board.html').read_text())
        (self.root/'post/fine/exports/clean/film.mp4').write_bytes(b'changed')
        self.assertNotEqual(self.cli('post','check','fine','--release','clean').returncode,0)
        (self.root/'post/fine/result/film.mp4').write_bytes(b'changed')
        self.assertNotIn('accepted_post',json.loads(self.ok('brief')))
