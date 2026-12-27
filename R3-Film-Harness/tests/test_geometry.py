import tempfile
import json
from pathlib import Path
from unittest.mock import patch
import test_harness as base
import geometry,casebook,worker,cut,cycle

class Geometry(base.OfflineShoot):
    test_inspect_choose_export_revise=None
    test_detached_and_restart=None

    def test_risk_is_shot_specific_and_private(self):
        film=dict(assets={'room':dict(kind='set',look='a low table')})
        c=dict(id='foo',shots=[dict(view='At @room he lifts a cup',s=2),
                            dict(view='Clouds passing above',s=3),
                            dict(view='他扶住柜台',s=2)])
        film['clips']=[c]
        self.assertEqual(geometry.risks(film,c),[[1,0,2],[3,5,7]])
        with tempfile.TemporaryDirectory() as w:
            store=Path(w)
            worker.write(store/'k.json',dict(topic='body_occlusion',proof='k',story='prior',text='private'))
            hits=casebook.lookup(film,['foo'],store)
            self.assertEqual(hits[0]['topic'],'body_occlusion')
            self.assertNotIn('private',str(hits))
            self.assertEqual(casebook.lookup(film,['else'],store),[])

    def test_keep_needs_specific_evidence_but_minor_can_pass(self):
        self.clip['shots'][0]['camera']='Low across the table.'
        self.save()
        out=self.cli('cycle','shoot','--gpu','0','--timeout','9','c01')
        self.assertEqual(out.returncode,0,out.stderr)
        state=worker.load(self.root/'.direction/state.json')
        row=state['packet']['c01']
        self.assertTrue(row['geometry']['frames'])
        choice=dict(take=row['take'],use='keep',picture='chart',sound='silence',decision='approved')
        doc=dict(batch=state['key'],clips={'c01':choice},next='advance',replan={})
        for status in (None,'fail'):
            if status:choice['geometry']={'1':{'status':status,'evidence':'missing torso'}}
            with self.assertRaisesRegex(ValueError,'body and occlusion'):
                cycle.decide(self.root,state,self.project,doc)
            self.assertFalse(cut.selected(self.root))
        choice['geometry']={str(n):dict(status='minor',evidence='fixture edge crop, harmless') for n in row['geometry']['shots']}
        cycle.decide(self.root,state,self.project,doc)
        self.assertIn('geometry',cut.selected(self.root)['c01']['note'])
