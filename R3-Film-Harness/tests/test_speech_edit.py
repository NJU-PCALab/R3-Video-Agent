"""Offline checks. Speech windows are fixtures, never inferred from the silent chart."""
import json
import unittest

import test_harness as fixtures
import review
import worker
from speech_edit import review_audio


def word(text, start, end):
    return dict(text=text, timestamp=[start, end])


class AudioWindows(unittest.TestCase):
    def test_subframe_truncation_both_sides_and_omission(self):
        words = [word('别', .99, 1.01), word('先', 1.99, 2.01),
                 word('走', 2.99, 3.01), word('啊', 3.99, 4.01)]
        evidence = dict(words=words, vad=[dict(start=.95, end=4.12)])
        out = review_audio(evidence, [(24, 48), (72, 96)], 120)
        self.assertEqual(out['flags'], ['word_cut', 'speech_cut'])
        for kind in out['flags']:
            self.assertEqual([item['at_frame'] for item in out['events'] if item['kind'] == kind],
                             [24, 48, 72, 96])

    def test_touching_not_crossing(self):
        evidence = dict(words=[word('去', .5, 1), word('别', 1, 1.5), word('走', 2, 3)],
                        vad=[dict(start=.5, end=1), dict(start=1, end=2), dict(start=2, end=3)])
        out = review_audio(evidence, [(0, 24), (48, 72)], 72)
        self.assertEqual(out['flags'], ['word_removed', 'speech_removed'])
        self.assertEqual(out['events'][0], dict(kind='word_removed', at_frame=24, text='别'))
        self.assertEqual(review_audio(evidence, [(0, 30), (30, 72)], 72)['events'], [])

    def test_first_word_from_zero_does_not_prove_speech_at_the_cut(self):
        crossing = dict(start=.25, end=1.3)
        after = dict(start=1, end=1.3)
        for vad, expected in (([crossing], True), ([after], False), ([], False), (None, None),
                              ([{}], None), ([{}, after], None), ([{}, crossing], True)):
            data = dict(words=[word('开场', 0, 1.2)], vad=vad)
            out = review_audio(data, [(24, 48)], 48)
            event = next(e for e in out['events'] if e['kind'] == 'word_cut')
            self.assertIs(event['voice_at_cut'], expected)

    def test_no_fake_edited_transcript_from_full_text_or_missing_timing(self):
        for e in (None, {}, {'text': '整段转写'}, {'vad': [dict(start=1, end=2)], 'text': '整段转写'}):
            out = review_audio(e, [(0, 36)], 72)
            self.assertEqual(out['words'], 'missing')
            self.assertIn('timing_unknown', out['flags'])
            self.assertNotIn('整段转写', json.dumps(out, ensure_ascii=False))
        self.assertIn('speech_cut', out['flags'])
        quiet = review_audio({'vad': [], 'words': [], 'text': ''}, [(0, 24)], 48)
        self.assertEqual(quiet['flags'], [])

    def test_bad_times_keep_other_cues(self):
        bad = [None, {}, 12, word('a', 1, 1), word('b', True, 1.1), word('c', .1, 99),
               word('d', .1, None), word('e', -.1, 1), word('f', .1, float('nan')),
               word('g', .1, float('inf')), word('h', 2, 1), word('', 0, .1)]
        out = review_audio(dict(words=bad + [word('留', .9, 1.1)], vad=[dict(start=0, end=False)]),
                           [(0, 24)], 72)
        self.assertEqual((out['words'], out['vad']), ('partial', 'invalid'))
        self.assertIn('word_cut', out['flags'])
        self.assertIn('timing_unknown', out['flags'])
        self.assertNotIn('word_without_voice', out['flags'])
        json.dumps(out, allow_nan=False)

    def test_partial_and_unordered_word_lists(self):
        for words in ([word('先', 0, .4)], [word('先', .35, .5), word('走', 0, .3)]):
            out = review_audio(dict(text='先走。', words=words, vad=[dict(start=0, end=.6)]),
                               [(0, 24)], 48)
            self.assertEqual(out['words'], 'partial')
            self.assertIn('timing_unknown', out['flags'])

    def test_kept_overlap_only_and_bounded_output(self):
        out = review_audio(dict(words=[word('嗯', .8, 1.2)], vad=[dict(start=1, end=1.2)]),
                           [(0, 24)], 48)
        self.assertIn('word_without_voice', out['flags'])
        many = [word('词' * 200, i/24, (i+1)/24) for i in range(30)]
        out = review_audio(dict(words=many, vad=[]), [(0, 48)], 48)
        self.assertEqual((len(out['events']), out['more']), (8, 22))
        self.assertLess(len(json.dumps(out, ensure_ascii=False)), 1000)


class CachedEvidence(fixtures.OfflineShoot):
    test_inspect_choose_export_revise = None
    test_detached_and_restart = None

    def check_cli(self, *args):
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_read_only_legacy_timing_uses_verified_movie_or_keeps_uncertainty(self):
        import audit
        self.check_cli('render','c01')
        self.check_cli('inspect','c01')
        folder,info=review.resolve(self.root,'c01')
        path=folder/'evidence.json'
        old=dict(worker.load(path),text='好',vad=[dict(start=.1,end=.7)])
        saved=dict(audio_sha256=old.pop('listen_sha256'),words=[word('好',.2,.6)],text='好',vad=old['vad'])
        worker.write(path,old)
        worker.write(folder/'asr.json',saved)
        wav=folder/'listen.wav'
        wav.write_bytes(b'different inspection')
        before={p.name:worker.digest(p) for p in folder.iterdir() if p.is_file()}
        self.assertEqual(audit.read_evidence(folder,info)['words'],saved['words'])
        self.assertEqual(before,{p.name:worker.digest(p) for p in folder.iterdir() if p.is_file()})
        for bad in [dict(saved,audio_sha256=worker.digest(wav)),dict(saved,text='错'),dict(saved,vad=[])]:
            worker.write(folder/'asr.json',bad)
            self.assertEqual(audit.read_evidence(folder,info),old)
        self.assertEqual(audit.read_evidence(folder,dict(info,sha256='other')),{})
        (folder/'asr.json').write_bytes(b'{')
        self.assertEqual(audit.read_evidence(folder,info),old)

    def test_cache_upgrade_provenance_and_refresh(self):
        self.check_cli('render', 'c01')
        self.check_cli('inspect', 'c01')
        folder, receipt = review.resolve(self.root, 'c01')
        path = folder / 'evidence.json'
        cache = folder / 'asr.json'
        old = dict(worker.load(path), text='好', vad=[dict(start=.1, end=.7)])
        saved = dict(audio_sha256=worker.digest(folder/'listen.wav'), model_path='/unused',
                     language='chinese', words=[word('好', .2, .6)], timestamp_credit='estimate',
                     text=old['text'], vad=old['vad'])
        worker.write(path, old)
        for stale in (dict(saved, audio_sha256='other'), dict(saved, text='另一句'), dict(saved, vad=[])):
            worker.write(cache, stale)
            self.check_cli('inspect', 'c01')
            self.assertNotIn('words', worker.load(path))
        worker.write(cache, saved)
        self.check_cli('inspect', 'c01')
        self.assertEqual(worker.load(path)['words'], saved['words'])
        cfg = self.root / 'runtime.json'
        worker.write(cfg, dict(worker.load(cfg), speech=dict(asr_python='/unused', asr_model_path='/unused')))
        worker.write(path, dict(old, video_sha256='other'))
        self.check_cli('inspect', 'c01')
        self.assertNotIn('words', worker.load(path))
        self.check_cli('inspect', 'c01', '--asr')
        self.check_cli('inspect', 'c01')
        fresh = worker.load(path)
        self.assertEqual(fresh['video_sha256'], receipt['sha256'])
        for name in ('audio_sha256', 'words', 'timestamp_credit'):
            self.assertEqual(fresh[name], saved[name])
        # A verified remote inspection survives local decoding of the same video.
        # Its ASR input and our freshly extracted WAV may have different bytes.
        remote = 'a' * 64
        worker.write(path, dict(fresh, audio_sha256=remote, listen_sha256=remote))
        worker.write(cache, dict(saved, audio_sha256=remote))
        self.check_cli('inspect', 'c01')
        local = worker.load(path)
        self.assertEqual(local['words'], saved['words'])
        self.assertEqual(local['audio_sha256'], remote)
        self.assertEqual(local['listen_sha256'], worker.digest(folder/'listen.wav'))
        self.assertNotEqual(local['audio_sha256'], local['listen_sha256'])
        self.assertEqual(worker.load(cache)['audio_sha256'], remote)
        worker.write(cache, {k: v for k, v in saved.items() if k not in ('words', 'timestamp_credit')})
        self.check_cli('inspect', 'c01', '--asr')
        self.assertNotIn('words', worker.load(path))
