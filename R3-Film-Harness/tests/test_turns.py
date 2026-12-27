"""Optional short-drama rehearsal. Offline, with no renderer configuration."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'r3-film'
sys.path.insert(0, str(SKILL / 'scripts'))
from dramaturgy import turns
from direct import compile_clip


class Turns(unittest.TestCase):
    def setUp(self):
        self.film = json.loads((SKILL/'assets'/'example.json').read_text())
        self.a, self.b, self.c = self.film['clips'][0]['shots']

    def test_unannotated_and_unchanged(self):
        saved = copy.deepcopy(self.film)
        report = turns(self.film)
        self.assertFalse(report['questions'] or report['changes'] or report['first_disclosure'])
        self.assertEqual(report['first_line_window']['span_s'], [0, 4])
        self.assertEqual(report['no_dialogue_windows_s'], [[4, 9]])
        self.assertEqual(saved, self.film)

    def test_identity_reveal_and_noninterference(self):
        clip = self.film['clips'][0]
        original = compile_clip(self.film, clip)
        self.a['story'] = dict(opens=['who','why'], reveals={'owner':['viewer']})
        self.b['story'] = dict(reveals={'owner':['viewer','yan']}, change='Bell returns.')
        self.c['story'] = dict(pays=['who'], uses={'owner':['yan']})
        r = turns(self.film)
        self.assertEqual(original, compile_clip(self.film, clip))
        self.assertEqual(r['first_disclosure']['owner']['viewer']['at'], 'c01.1')
        self.assertEqual(r['first_disclosure']['owner']['yan']['at'], 'c01.2')
        self.assertEqual(r['changes'][0]['span_s'], [4,6])
        self.assertEqual([q['span_s'] for q in r['questions']], [[0,9],[0,None]])
        self.assertEqual([row['check'] for row in r['revisit']], ['open_promise'])

    def test_silent_across_clips_and_invalid_annotations(self):
        del self.a['lines']
        self.a['story'] = {'reveals': [123]}
        self.b['story'] = {'uses': {'letter':['visitor']}}
        self.film['clips'].append(dict(id='next',shots=[self.film['clips'][0]['shots'].pop()]))
        report = turns(self.film)
        self.assertIsNone(report['first_line_window'])
        self.assertEqual(report['no_dialogue_windows_s'], [[0,9]])
        self.assertEqual(len(report['revisit']), 2)
        self.c['lines']=[['yan','等等。']]
        self.assertEqual(turns(self.film)['no_dialogue_windows_s'], [[0,6]])

    def test_command_is_plan_only(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'film.json'
            path.write_text(json.dumps(self.film))
            cmd=[sys.executable,'-B',str(SKILL/'scripts/film.py'),d,'story','--turns']
            r=subprocess.run(cmd,check=True,capture_output=True,text=True)
            self.assertEqual(json.loads(r.stdout),turns(self.film))
            for args in (['--actual'],['--clip','c01'],['--cut','example']):
                r=subprocess.run(cmd+args,capture_output=True,text=True)
                self.assertNotEqual(r.returncode,0)
                self.assertIn('alone',r.stderr)
            self.assertEqual(list(path.parent.iterdir()),[path])
