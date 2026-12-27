"""Offline replay of prompt, transcript, VAD and cut comparisons."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'r3-film' / 'scripts'))
from triage import assess


def plan(words="你还回来吗"):
    return dict(prompt=f"retain in [Shot 1], [Shot 2].\n[Shot 1] He is ready to go. <d>[Chinese] {words}</d>\n"
                       "[Shot 2] At 00:05.500, hard cut to him.",
                seconds=9.5, dialogue=[[1, 'a', words]] if words else [])


def heard(text="你还回来吗", **changes):
    return dict(dict(text=text, possible_cuts=[5.25], vad=[dict(start=1, end=2)]), **changes)


class Triage(unittest.TestCase):
    def test_clean_no_auto_accept(self):
        result = assess(plan(), heard("你，还回来吗？"))
        self.assertEqual(result, dict(flags=[], details=[], priority="sample"))

    def test_repetition_is_relative_to_script(self):
        self.assertIn("repeat", assess(plan(), heard("你还回来吗你还回来吗"))["flags"])
        self.assertEqual(assess(plan("走吧走吧"), heard("走吧走吧"))["flags"], [])

    def test_chinese_additions_and_omissions(self):
        for src, actual, flag in [("放你兜里等你回来", "放你兜里贵日待等你回来", "extra_words"),
                                  ("好我送你去", "好", "missing_words"),
                                  ("我给你点灯", "我给你的点灯", "extra_words"),
                                  ("头一回给人领航", "头一回人领航", "missing_words"),
                                  ("我不回家", "我回家", "missing_words"),
                                  ("我能回家", "我不回家", "word_change")]:
            with self.subTest(actual=actual):
                result = assess(plan(src), heard(actual))
                self.assertIn(flag, result["flags"])
                self.assertEqual(result["priority"], "review")

    def test_spelling_and_minor_changes_are_advisory(self):
        for src, actual in [("碎碎爹", "穗穗爹"), ("回来这儿", "回来这"), ("那颗门牙啊", "那颗门牙")]:
            with self.subTest(actual=actual):
                result = assess(plan(src), heard(actual))
                self.assertTrue(result["flags"])
                self.assertEqual(result["priority"], "sample")

    def test_spoken_direction(self):
        result = assess(plan(), heard("你还He is ready to go回来吗"))
        self.assertIn("direction_leak", result["flags"])
        self.assertIn("unexpected_english", result["flags"])
        self.assertEqual(result["priority"], "review")
        words = "听我说 He is ready to go"
        self.assertEqual(assess(plan(words), heard(words))["flags"], [])

    def test_no_voice_is_not_missing_measurement(self):
        self.assertIn("no_voice", assess(plan(), heard(vad=[]))["flags"])
        self.assertIn("empty_asr", assess(plan(), heard(""))["flags"])
        self.assertIn("missing_asr", assess(plan(), None)["flags"])
        self.assertIn("missing_vad", assess(plan(""), dict(text=""))["flags"])
        self.assertEqual(assess(plan(""), heard("", vad=[]))["flags"], [])

    def test_ambience_and_silent_hallucinations(self):
        self.assertEqual(assess(plan(""), heard("He is ready to go", vad=[]))["flags"], ["asr_without_voice"])
        self.assertIn("unplanned_speech", assess(plan(""), heard("欢迎光临"))["flags"])
        self.assertIn("unplanned_activity", assess(plan(""), heard(""))["flags"])

    def test_cut_mismatch_without_counting_asset_tags(self):
        for cuts, flag in [([], "cut_count"), ([4, 6], "cut_count"), ([3], "cut_timing"),
                           (None, "cuts_unknown"), ([float("nan")], "cuts_unknown")]:
            with self.subTest(cuts=cuts):
                result = assess(plan(), heard(possible_cuts=cuts))
                self.assertEqual(result["priority"], "review")
                self.assertEqual(result["flags"], [flag])
        self.assertEqual(assess(dict(plan(), prompt="[Shot 1] long take"), heard(possible_cuts=[]))["flags"], [])

    def test_duration(self):
        self.assertEqual(assess(plan(), heard(), dict(duration=10.125))["priority"], "sample")
        self.assertEqual(assess(plan(), heard(), dict(duration=10.125, video_seconds=8.75))["priority"], "review")


if __name__ == "__main__":
    unittest.main()
