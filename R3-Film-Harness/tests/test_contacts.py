"""Native frame review with a test chart and digital silence, no renderer."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills' / 'r3-film' / 'scripts'))
import contacts
from worker import digest, fingerprint, load, write


class Windows(unittest.TestCase):
    def test_only_local_rises_within_the_requested_interval(self):
        self.assertEqual(contacts._rises([-90] * 100, 0, 1), [])
        self.assertEqual(contacts._rises([-20] * 100, 0, 1), [])
        levels = [-55.] * 100
        levels[5], levels[30:33], levels[80] = -12, [-20, -11, -15], -17
        cues = contacts._rises(levels, .3, .81)
        self.assertEqual([c['peak'] for c in cues], [.315, .805])
        self.assertEqual(cues[0]['start'], .3)
        self.assertEqual(cues[1]['end'], .81)
        self.assertEqual(cues[0]['rise_db'], 44)

    def test_limits_before_file_access(self):
        for a, b in [(-1, 1), (1, 1), (0, 6.1), (0, float('nan')), (1, float('inf'))]:
            with self.assertRaisesRegex(ValueError, 'six seconds'):
                contacts.contacts(None, 'scene/a', a, b)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg and FFprobe')
class NativeFrames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='frame review ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.take = self.root / 'takes' / 'scene' / 'a'
        self.media = self.take / 'native.mp4'
        self.take.mkdir(parents=True)

    def chart(self, fps=24):
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                        f'testsrc2=size=224x128:rate={fps}', '-f', 'lavfi', '-i',
                        'anullsrc=r=48000:cl=stereo', '-t', '2', '-c:v', 'mpeg4',
                        '-c:a', 'aac', str(self.media)], check=True, timeout=20)
        request = {'prompt':'test chart'}
        write(self.take / 'request.json', request)
        write(self.take / 'binding.json', request)
        write(self.take / 'receipt.json', dict(sha256=digest(self.media),
                                               request_sha256=fingerprint(request)))
        write(self.take / 'evidence.json', {'existing':True})

    def test_native_positions_and_partial_last_sheet(self):
        self.chart()
        before = {p.name:digest(p) for p in self.take.iterdir()}
        result = contacts.contacts(self.root, 'scene/a', 2 / 24, 27 / 24)
        self.assertEqual({p.name:digest(p) for p in self.take.iterdir()}, before)
        self.assertFalse((self.root / 'decisions.jsonl').exists())
        self.assertEqual(result['transients'], [])
        self.assertEqual([(s['from_frame'], s['until_frame']) for s in result['sheets']],
                         [(2, 26), (26, 27)])
        page = self.root / result['index']
        self.assertIn(self.root / 'contacts', page.parents)
        self.assertEqual(load(page.with_name('report.json')), result)
        self.assertEqual(page.read_text().count('<span'), 25)

        # Verify source identity across the page break using actual decoded pixels.
        def rgb(path, vf):
            return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', vf,
                                            '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo',
                                            '-'], timeout=20)
        tile = rgb(self.root / result['sheets'][1]['path'], 'crop=448:256:0:0')
        frame = rgb(self.media, 'trim=start_frame=26:end_frame=27,scale=448:256')
        self.assertEqual(len(tile), 448 * 256 * 3)
        self.assertTrue(tile == frame, 'The first cell on page two must be native frame 26')

    def test_bounds_and_receipts(self):
        self.chart()
        for a, b in [(0, 2.1), (.01, .02)]:
            with self.assertRaisesRegex(ValueError, 'within'):
                contacts.contacts(self.root, 'scene/a', a, b)
        write(self.take / 'request.json', {'prompt':'different'})
        with self.assertRaisesRegex(ValueError, 'Changed'):
            contacts.contacts(self.root, 'scene/a', 0, 1)
        write(self.take / 'request.json', {'prompt':'test chart'})
        self.media.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Changed'):
            contacts.contacts(self.root, 'scene/a', 0, 1)
        self.assertFalse((self.root / 'contacts').exists())

    def test_does_not_convert_another_clock_to_24(self):
        self.chart(25)
        with self.assertRaisesRegex(ValueError, '24 fps'):
            contacts.contacts(self.root, 'scene/a', 0, 1)
        self.assertFalse((self.root / 'contacts').exists())
