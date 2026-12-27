"""Unit checks on ordered source ranges, and CLI runs on a playback fixture."""
import json, math, shutil
from decimal import Decimal
import unittest
from pathlib import Path
import test_harness as fixtures
import audit,cut,events,handoff,review,timeline,worker
from timeline import frame_at, ranges, changes


def edit(k,a,b,**kw):
    return dict(clip=k,take='t',sha256='a'*64,start=a/24,end=b/24,**kw)


class Timeline(unittest.TestCase):
    def test_clocks(self):
        self.assertEqual(frame_at('00:01:15.25'),1806)
        self.assertEqual(frame_at('1:15.2499'),1805)
        self.assertEqual(frame_at('1806f'),1806)
        for bad in ('','60:60','1:60:03','-2','1e3','nAn','nan','4.5f','+1','2:3:4:5'):
            with self.subTest(bad=bad),self.assertRaises(ValueError): frame_at(bad)
        for f in range(5000):
            self.assertEqual(frame_at(str((f*1000+23)//24/1000)),f)

    def test_skipped_time_not_used_and_crop_is_absolute(self):
        e=edit('c',5,242,from_frame=1739,omit=[72,186],crop=[186,192,0,20,140,80])
        retained=list(range(5,72))+list(range(186,242))
        self.assertEqual(timeline.crop_at(e,185),None)
        self.assertEqual(timeline.crop_at(e,186),[0,20,140,80])
        self.assertIsNone(timeline.crop_at(e,192))
        self.assertIsNone(timeline.to_source(e,1862))
        for f in range(243):
            n=timeline.to_cut(e,f)
            if f in retained:
                self.assertEqual(n,1739+retained.index(f))
                self.assertEqual(timeline.to_source(e,n),f)
            else:self.assertIsNone(n)
        self.assertEqual([(round(s['start']*24),round(s['end']*24))
                          for s in handoff.edge(e,58,tail=True)],[(70,72),(186,242)])
        self.assertEqual([(round(s['start']*24),round(s['end']*24))
                          for s in handoff.edge(e,70,tail=False)],[(5,72),(186,189)])

    def test_recheck_only_changed_joins(self):
        p={k:edit(k,0,24) for k in 'abc'}
        m={'timeline':list(p.values())}
        f={'clips':[dict(id=k) for k in p]}
        def diff(**updates):return changes(m,f,{**p,'b':dict(p['b'],**updates)})
        self.assertFalse(diff(note='new',start=0.001))
        self.assertEqual(diff(start=.25)['review_joins'],[['a','b']])
        self.assertEqual(diff(end=.75)['review_joins'],[['b','c']])
        self.assertEqual(diff(omit=[8,12])['review_joins'],[['b','b']])
        self.assertEqual(diff(gain_db=-2)['review_joins'],[['a','b'],['b','c']])
        self.assertEqual(diff(crop=[3,8,0,0,10,8]),{'changed':['b']})
        self.assertFalse(diff(crop=[40,44,0,0,10,8]))
        self.assertEqual(changes(m,f,{k:p[k] for k in 'ac'}),{'unselected':['b']})
        f['clips'].reverse()
        self.assertTrue(changes(m,f,p)['reordered'])
        f['clips'].pop(1)
        self.assertEqual(changes(m,f,p)['review_joins'],[['c','a']])

    def test_watchlist_ignores_asr_lead_and_collapses_cues(self):
        r=dict(start=0,end=224,spans=[(0,100,20,120),(100,224,160,284)],
               audio=dict(events=[dict(kind='word_cut',voice_at_cut=False,at_frame=20)]))
        self.assertEqual(audit.watchlist([r],[]),[dict(frame=100,why='rejoin')])
        r['audio']['events'].append(dict(kind='speech_cut',at_frame=120))
        self.assertEqual(audit.watchlist([r],[dict(kind='silence',start=99,end=119)]),
                         [dict(frame=100,why='voice_edge')])
        r['audio']['events'].append(dict(kind='speech_cut',at_frame=284))
        self.assertEqual(audit.watchlist([r],[])[1],dict(frame=223,why='voice_edge'))

    def test_watchlist_uses_retained_activity_only_and_points_into_overlap(self):
        r=dict(start=0,end=224,spans=[(0,100,20,120),(100,224,160,284)],
               voice_windows=[(5.6,6.1)])
        quiet=dict(start=103,end=220,kind='silence')
        self.assertEqual(audit.watchlist([r],[quiet])[1],dict(frame=161,why='silence'))
        r['voice_windows'].append((11,11.5))
        self.assertEqual(audit.watchlist([r],[quiet])[0],dict(frame=210,why='quiet_over_voice'))

    def test_watchlist_caps_dispersed_suggestions_and_keeps_every_raw_cue(self):
        cues=[dict(start=i,end=i+12,kind='black') for i in range(0,1000,70)]
        self.assertEqual([e['frame'] for e in audit.watchlist([],cues)],[6,76,146,216])
        self.assertEqual(len(cues),15)

    def test_search_is_bound_to_planned_lines_not_transcript(self):
        data=dict(clips=[dict(id='a'+str(n),take='abc',images=['item'],voices={'cast':'hero'},
             planned=[[2,'cast','是你，来了！']],start=n,end=n+1) for n in range(12)])
        r=audit.search(data,'你来了')
        self.assertEqual(r['more'],4)
        self.assertEqual(len(audit.search(data,'cast',offset=8)['matches']),4)
        self.assertEqual(len(audit.search(data,'hero')['matches']),8)
        self.assertFalse(audit.search(data,'tem')['matches'])
        self.assertFalse(audit.search(data,'unspoken')['matches'])


class Media(fixtures.OfflineShoot):
    test_inspect_choose_export_revise=None
    test_detached_and_restart=None

    def ok(self,*args):
        p=self.cli(*args)
        self.assertEqual(p.returncode,0,p.stderr)
        return p.stdout

    def test_readonly_audition_and_adoption_with_neighbors(self):
        self.ok('render','c01','c02')
        self.ok('select','c01','one','--omit-frames','12','36')
        self.ok('select','c02','two')
        journal=self.root/'decisions.jsonl'
        original=journal.read_bytes()
        self.assertNotEqual(self.cli('audition','c02').returncode,0)
        args=('audition','c02','--seconds','1.25','--omit-frames','18','30','--gain-db','-2')
        receipt=json.loads(self.ok(*args))
        self.assertEqual(receipt['delta_frames'],-12)
        trial=receipt['trial']
        folder=self.root/'trials'/trial
        info=worker.load(folder/'trial.json')
        self.assertFalse((self.root/'cuts').exists())
        for k,length in [('before',72),('after',60)]:
            self.assertEqual(info[k]['start'],24)
            self.assertEqual(fixtures.film.avcheck(folder/(k+'.mp4'))['frames'],length)
        self.assertEqual(original,journal.read_bytes())
        self.assertTrue((folder/'index.html').is_file())
        adopt=('select','c02','approved','--trial',trial)
        self.assertNotEqual(self.cli(*adopt,'--gain-db','0').returncode,0)
        self.assertNotEqual(self.cli('select','c01','wrong','--trial',trial).returncode,0)
        self.ok('select','c01','neighbor changed','--end','1.5')
        self.assertNotEqual(self.cli(*adopt).returncode,0)
        self.ok('select','c01','restored','--omit-frames','12','36')
        self.ok(*adopt)
        self.assertEqual(cut.selected(self.root)['c02']['omit'],[18,30])
        self.assertEqual(cut.selected(self.root)['c02']['trial'],trial)
        self.assertNotEqual(self.cli(*adopt).returncode,0)
        self.ok('select','c02','restored')
        (folder/'after.mp4').write_bytes(b'bad')
        self.assertNotEqual(self.cli(*adopt).returncode,0)
        self.assertIsNone(cut.selected(self.root)['c02']['omit'])

    def test_audit_complete_partial_damage_and_script_free_windows(self):
        self.ok('render','c01')
        self.ok('select','c01','reason','--start','.25','--omit-frames','13','18','--end','1.75')
        self.ok('export','copy','--partial')
        flags=json.loads(self.ok('audit','copy','--desk','--scan'))
        self.assertEqual(flags['frames'],31)
        self.assertEqual(flags['interior_joins'],[7])
        self.assertEqual(flags['decode'],'ok')
        self.assertTrue(flags['needs_reconciliation'])
        self.assertTrue(flags['partial'])
        self.assertEqual(flags['scan_cues'],1)
        master=self.root/'cuts/copy'
        self.assertTrue((master/'audit.html').is_file())
        pair=json.loads(self.ok('audit','copy','--at','6f','--at','7f'))
        self.assertEqual([e['native_frame'] for e in pair],[12,18])
        self.assertEqual(pair[1]['resume_after_skip'],[13,18])
        self.assertNotIn('prompt',pair[1])
        self.assertEqual(json.loads(self.ok('audit','copy','--at','0','--prompt'))['prompt'],self.plan()['prompt'])
        for args in [('--at','31f'),('--prompt',),('--at','0','--scan'),('--blind','3'),('--offset','0'),('--at','0','--blind','1','--prompt')]:
            self.assertNotEqual(self.cli('audit','copy',*args).returncode,0)
        answer=json.loads(self.ok('audit','copy','--find','师傅','--find','yan'))
        self.assertEqual(answer['师傅']['matches'][0]['clip'],'c01')
        self.assertEqual(answer['yan']['matches'][0]['clip'],'c01')
        blind=('audit','copy','--at','7f','--blind','1')
        w=json.loads(self.ok(*blind))
        self.assertIn(6,w['frames'])
        self.assertIn(7,w['frames'])
        self.assertNotIn('师傅',json.dumps(w,ensure_ascii=False))
        self.assertEqual(json.loads(self.ok(*blind)),w)
        (self.root/w['audio']).write_bytes(b'bad')
        self.assertNotEqual(self.cli(*blind).returncode,0)
        folder,receipt=review.resolve(self.root,'c01')
        self.assertIn('binding_sha256',receipt)
        b=worker.load(folder/'binding.json')
        worker.write(folder/'binding.json',dict(b,dialogue=[['wrong']]))
        self.assertEqual(self.cli('audit','copy').returncode,2)
        self.assertEqual(self.cli('audit','copy','--at','0').returncode,2)
        self.assertEqual(json.loads(self.ok('brief'))['counts'],{'unconfirmed':1,'ready':1})
        receipt.pop('binding_sha256')
        worker.write(folder/'receipt.json',receipt)
        self.assertEqual(self.cli('audit','copy').returncode,2)
        worker.write(folder/'binding.json',b)
        self.assertEqual(self.cli('audit','copy').returncode,0)
        meta=worker.load(master/'edit.json')
        meta['timeline'][0]['gain_db']=12
        worker.write(master/'edit.json',meta)
        self.assertNotEqual(self.cli('audit','copy').returncode,0)
        self.assertEqual(json.loads(self.ok('brief'))['delivery']['state'],'unverified')
        self.ok('plan')
        meta.pop('manifest_sha256')
        worker.write(master/'edit.json',meta)
        self.assertEqual(json.loads(self.ok('audit','copy'))['edit_delta']['changed'],['c01'])
        (master/'preview.mp4').write_bytes(b'truncated')
        self.assertNotEqual(self.cli('audit','copy').returncode,0)
