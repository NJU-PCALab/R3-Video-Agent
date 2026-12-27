"""Offline screenplay rehearsal, with no files or requests on the render path."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'r3-film'
sys.path.insert(0, str(SKILL / 'scripts'))
from direct import compile_clip
from dramaturgy import preview


class Dramaturgy(unittest.TestCase):
    def setUp(self):
        self.film = json.loads((SKILL / 'assets' / 'example.json').read_text())
        self.clip = self.film['clips'][0]
        self.call, self.bell, self.turn = self.clip['shots']

    def test_no_notes_no_inference_and_no_writes(self):
        with tempfile.TemporaryDirectory(prefix='story space ') as work:
            path = Path(work) / 'film.json'
            data = json.dumps(self.film).encode()
            path.write_bytes(data)
            result = subprocess.run(
                [sys.executable, '-B', str(SKILL / 'scripts' / 'film.py'), work,
                 'story', '--clip', 'c01'], check=True, capture_output=True, text=True)
            self.assertEqual(list(path.parent.iterdir()), [path])
            self.assertEqual(path.read_bytes(), data)
        report = json.loads(result.stdout)
        self.assertEqual(report['timing'], dict(planned_s=9, target_s=9, shots=3,
                         annotated=0, lines=1, line_window_s=4, no_line_s=5))
        self.assertEqual(report['clips'][0]['shots'][0]['lines'], self.call['lines'])
        self.assertEqual(report['clips'][0]['shots'][1]['span_s'], [4, 6])
        self.assertFalse(report['links'] or report['revisit'])

    def test_silent_event_and_links_across_clips(self):
        del self.call['lines']
        self.call['story'] = dict(goal='Get inside', opens=['answer'], out={'door':'shut'})
        self.bell['story'] = dict(event='ring', reveals={'answer':['viewer','yan']})
        self.turn['story'] = {'change':'Looks back', 'because':['ring'], 'pays':['answer'],
                              'uses':{'answer':['yan']}, 'in':{'door':'shut'}}
        self.clip['shots'].pop()
        self.film['clips'].append(dict(id='end', shots=[self.turn]))
        before = copy.deepcopy(self.film)
        for focus in ('end', 'c01'):
            report = preview(self.film, focus)
            self.assertEqual([c['id'] for c in report['clips']], [focus])
            self.assertEqual(report['timing']['no_line_s'], 9)
            self.assertFalse(report['revisit'])
            self.assertEqual({r['kind']: r['gap_s'] for r in report['links']},
                             dict(event=0, witness=0, setup=2, state=2))
        self.assertEqual(self.film, before)

    def test_viewer_does_not_teach_actor_and_future_is_not_evidence(self):
        self.call['story'] = dict(reveals={'open':['viewer']}, out={'door':'shut'})
        self.bell['story'] = {'uses':{'open':['viewer','yan']}, 'because':['turn'],
                              'pays':['reply'], 'in':{'door':'open'}}
        self.turn['story'] = dict(event='turn', opens=['reply'], reveals={'open':['yan']})
        self.clip.update(after=['turn'], needs={'turn':{'door':'open'}})
        planned = compile_clip(self.film, self.clip)
        report = preview(self.film)
        checks = {r['check']: r for r in report['revisit']}
        self.assertEqual(set(checks), {'no_prior_event','no_prior_setup','no_prior_witness',
                                      'state_change','open_promise'})
        self.assertEqual(checks['state_change']['source'], 'c01.1')
        self.assertEqual(checks['no_prior_witness']['who'], 'yan')
        self.assertEqual(report['links'][0]['who'], 'viewer')
        for shot in self.clip['shots']:
            del shot['story']
        self.assertEqual(planned, compile_clip(self.film, self.clip))

    def test_same_shot_order_unknown_and_bad_notes_stay_advisory(self):
        self.call['story'] = dict(event='turn', because='bad list', uses={'open':['yan']},
                                  reveals={'open':['yan']}, rehearsed_s=4.7)
        self.bell['story'] = dict(event='turn', rehearsed_s=False, uses={'open':['yan']})
        self.turn['story'] = []
        report = preview(self.film)
        checks = [r['check'] for r in report['revisit']]
        self.assertCountEqual(checks, ['invalid_field'] * 3 + ['duplicate_event',
                              'no_prior_witness','rehearsal_over'])
        self.assertEqual(next(r['extra_s'] for r in report['revisit'] if 'extra_s' in r), 0.7)
        self.assertEqual(report['links'][0]['source'], 'c01.1')
        with self.assertRaisesRegex(ValueError, 'Unknown clip'):
            preview(self.film, 'unknown')

    def test_two_lines_share_window_and_compiler_boundaries(self):
        self.call['lines'].append(['yan', '还在吗？'])
        self.call['s'] = self.bell['s'] = self.turn['s'] = 1.3333
        report = preview(self.film)
        timing = report['timing']
        self.assertEqual(timing['lines'], 2)
        self.assertEqual(timing['line_window_s'], 1.333)
        self.assertEqual(timing['planned_s'], compile_clip(self.film, self.clip)['seconds'])
        self.assertEqual(report['clips'][0]['shots'][2]['span_s'], [2.667, 4.0])
