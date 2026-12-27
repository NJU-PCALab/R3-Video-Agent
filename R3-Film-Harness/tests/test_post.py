"""Offline delivery tests. Local media only."""
from pathlib import Path
import sys, subprocess, unittest, tempfile, io
from contextlib import redirect_stdout
import importlib.util
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/r3-film/scripts'))
import post
from worker import write,load,digest


class Clock(unittest.TestCase):
    def setUp(self):
        self.idx=dict(frames=90,voice=[[3,22]],words=[],uncertain=[],chapters=[
            dict(clip='a',start=0,end=32),dict(clip='b',start=32,end=90)])
        self.plan=dict(speed=1.25,omit=[dict(start=40,end=50,why='empty')],rates=[],protect=[],extra_voice=[])

    def test_source_clock_voice_and_removed_range(self):
        spans,_=post.compile_edits(self.idx,self.plan)
        self.assertEqual(spans,[[0,40,0,32],[50,90,32,64]])
        self.assertEqual(post.project(spans,43),32)
        self.assertEqual(post.project(spans,50),32)
        self.assertEqual(post.voices(self.idx,self.plan,spans),[[4800,35200]])
        self.assertEqual(post.retained(spans)[31:33],[39,50])

    def test_real_filter_and_trace_agree_on_half_ties_and_gaps(self):
        spans=[[0,16,0,11],[16,35,11,25],[46,78,25,51],[80,94,51,65]]
        raw=bytes(x for x in range(94) for _ in range(4))
        result=subprocess.check_output(['ffmpeg','-v','error','-f','rawvideo','-pix_fmt','gray','-s','2x2',
            '-r','24','-i','-','-vf',post.select_filter(spans),'-pix_fmt','gray','-f','rawvideo','-'],input=raw)
        self.assertEqual(list(result[::4]),post.retained(spans))
        z=post.chapter_map(self.idx,spans)[1]['start']
        self.assertTrue(result[(z-1)*4]<32<=result[z*4])

    def test_trims_never_inferred_from_missing_speech(self):
        self.plan['extra_voice']=[[40,52]]
        with self.assertRaisesRegex(ValueError,'Replay'): post.compile_edits(self.idx,self.plan)
        self.plan['omit'][0]['listened']='Checked new boundary'
        self.assertTrue(post.compile_edits(self.idx,self.plan)[1])
        self.plan['protect']=[[46,53]]
        with self.assertRaisesRegex(ValueError,'protected'): post.compile_edits(self.idx,self.plan)

    def test_invalid_spans(self):
        for rates in ([[5,70,2],[30,90,1.25]],[[10,12,1.5]],[[2,9,3]],[[0,91,1.25]]):
            self.plan['rates']=rates
            with self.assertRaises(ValueError): post.compile_edits(self.idx,self.plan)

    def test_rate_through_speech_is_flagged(self):
        self.plan['rates']=[[0,14,1.5]]
        self.assertEqual(post.compile_edits(self.idx,self.plan)[1][0]['listen_speed_change'],14)

    def test_mixed_native_takes_and_gap(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d)
            e=dict(clip='one',take='first',start=0,end=2,from_frame=0,to_frame_exclusive=36,
                   omit=[12,24],sha256='hash')
            write(r/'takes/one/first/evidence.json',dict(video_sha256='hash',vad=[dict(start=1.25,end=1.5)]))
            e2=dict(e,take='next',from_frame=36,to_frame_exclusive=84,omit=None)
            x=post.index(r,dict(timeline=[e,e2],facts=dict(frames=84)))
            self.assertEqual(x['voice'],[[18,24]])
            self.assertEqual(x['uncertain'],[[36,84]])
            self.assertEqual(len(x['chapters']),1)

    @unittest.skipUnless(importlib.util.find_spec('numpy'),'Optional post runtime')
    def test_envelope_and_pitch(self):
        import numpy as np
        rate=post.RATE
        env=post.envelope(0,2*rate,[(rate,rate+2400)],12,.1,.1)
        self.assertAlmostEqual(float(env[rate]),10**(-12/20),places=5)
        self.assertTrue(env[0]==env[-1]==0 and env[rate-3000]<1 and env[rate+25000]==1)
        tone=np.sin(2*np.pi*425*np.arange(2*rate)/rate)
        out=post.tempo(np.stack([tone,tone],axis=1).astype('<f4'),[[0,48,0,32]])
        self.assertEqual(len(out),32*2000)
        self.assertLess(abs(np.abs(np.fft.rfft(out[5000:53000,0])).argmax()-425),2)


@unittest.skipUnless(importlib.util.find_spec('numpy'),'Optional post runtime')
class Delivery(unittest.TestCase):
    def test_render_iterate_trace_and_reject_stale(self):
        with tempfile.TemporaryDirectory() as tmp,redirect_stdout(io.StringIO()):
            r=Path(tmp).resolve(); c=r/'cuts/story'; c.mkdir(parents=True)
            source=c/'film.mp4'
            post.ff('-f','lavfi','-i','testsrc2=s=96x64:r=24:d=4','-f','lavfi','-i',
                    'sine=frequency=430:sample_rate=48000:duration=4','-c:v','libx264','-c:a','aac',source)
            post.ff('-f','lavfi','-i','sine=frequency=218:duration=2',r/'score.wav')
            e=dict(clip='c01',take='a',sha256='a',start=0,end=4,from_frame=0,to_frame_exclusive=96)
            rec=dict(timeline=[e],missing=[],facts=dict(frames=96),sha256=digest(source))
            write(c/'edit.json',rec)
            post.main(r,'plan','cuts/story','a')
            path=r/'post/a/plan.json'
            plan=load(path);plan['music']=[dict(file='score.wav',at=96,end_at=True,seconds=2)]
            plan['omit']=[dict(start=34,end=46,why='empty </script>',listened='no meaningful speech')]
            write(path,plan)
            post.main(r,'render','a')
            checksum=digest(r/'post/a/result/film.mp4')
            with self.assertRaises(ValueError):post.main(r,'render','a')
            with self.assertRaises(OSError):post.main(r,'next','a','b')
            post.main(r,'inspect','a')
            self.assertNotIn('empty </script>',(r/'post/a/result/review.html').read_text())
            post.main(r,'review','a','revise','--picture','ok','--sound','ok','--pacing','try faster')
            post.main(r,'next','a','b')
            path=r/'post/b/plan.json'
            plan=load(path);plan['speed']=1.5;write(path,plan)
            post.main(r,'render','b')
            out=post.verify(r/'post/b')
            self.assertEqual(out['frames'],56)
            self.assertEqual(out['scan']['decoded'],56)
            self.assertEqual(digest(r/'post/a/result/film.mp4'),checksum)
            self.assertEqual(digest(source),rec['sha256'])
            post.main(r,'trace','b','0')
            e['take']='changed';write(c/'edit.json',rec)
            with self.assertRaisesRegex(ValueError,'master changed'): post.main(r,'trace','b','1')


class FinishingDefaults(unittest.TestCase):
    def test_named_pacing_matches_numeric_schedule(self):
        idx=dict(frames=600,chapters=[],voice=[],words=[],uncertain=[])
        plan=dict(speed=1.25,omit=[],protect=[],extra_voice=[],
                  rates=[[0,120,'banter'],[120,240,'handoff'],[240,360,'reveal'],[360,480,'pickup']])
        literal=dict(plan,rates=[[0,120,1.34],[120,240,1.2],[240,360,1.14],[360,480,1.5]])
        self.assertEqual(post.compile_edits(idx,plan),post.compile_edits(idx,literal))
        with self.assertRaises(ValueError): post.compile_edits(idx,dict(plan,rates=[[0,500,'typo']]))

    @unittest.skipUnless(importlib.util.find_spec('numpy'),'Optional post runtime')
    def test_acceptance_and_branded_delivery(self):
        import delivery
        from worker import fingerprint
        with tempfile.TemporaryDirectory() as tmp,redirect_stdout(io.StringIO()):
            root=Path(tmp).resolve()
            folder=root/'post/base'; res=folder/'result'
            res.mkdir(parents=True)
            film=res/'film.mp4'
            post.ff('-f','lavfi','-i','testsrc2=s=640x360:r=24:d=1','-f','lavfi','-i',
                    'sine=frequency=256:sample_rate=48000:duration=1','-c:v','libx264','-c:a','aac',film)
            rep=dict(sha256=digest(film),frames=24)
            write(res/'report.json',dict(rep,stamp=fingerprint(rep)))
            note=dict(sha256=digest(film),report=fingerprint(rep),decision='compare')
            write(folder/'review.json',note)
            with self.assertRaises(ValueError): post.main(root,'deliver','base','release')
            write(folder/'review.json',dict(note,decision='accept'))
            post.main(root,'deliver','base','plain')
            self.assertEqual(digest(folder/'exports/plain/film.mp4'),rep['sha256'])
            with self.assertRaises(ValueError): post.main(root,'deliver','base','plain')
            if not importlib.util.find_spec('PIL'): self.skipTest('Needs Pillow')
            try: delivery.typeface(None)
            except ValueError: self.skipTest('No default font on test host')
            post.main(root,'deliver','base','social','--brand')
            rec=load(folder/'exports/social/receipt.json')
            self.assertEqual(rec['mark_frames'],24)
            self.assertEqual(rec['watermark']['text'],'R3 Film Harness')
            self.assertEqual(rec['audio'],delivery.audio_id(film))
            self.assertEqual(digest(film),rep['sha256'])
            raw,mark=delivery.typography(640,360,None)
            with self.assertRaisesRegex(ValueError,'wordmark'): delivery.verify_mark(film,film,raw,mark,24)
