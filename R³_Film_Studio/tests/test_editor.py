"""Exercise the editor with media created exclusively in a temporary directory."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'studio'))
from editor import Editor


class EditorTest(unittest.TestCase):
    def test_trim_and_export_with_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            movie = root/'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=24',
                            '-f', 'lavfi', '-i', 'sine=frequency=400:sample_rate=48000',
                            '-t', '1', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(movie)],
                           check=True, timeout=20)
            source = movie.read_bytes()
            editor = Editor(root/'editing', lambda project, token: movie if token == 'example' else None)
            try:
                rows = [dict(media_id='example', in_s=0.25, out_s=0.75)] * 2
                editor.submit('project', rows)
                end = time.monotonic()+30
                while time.monotonic() < end:
                    state = editor.status('project')
                    if state['jobs'][0]['status'] not in ('queued','running'):
                        break
                    time.sleep(.05)
                self.assertEqual(state['jobs'][0]['status'], 'completed', state['jobs'])
                out = editor.media('project', state['current'])
                self.assertIsNotNone(out)
                self.assertEqual(source, movie.read_bytes())
                streams = json.loads(subprocess.check_output(
                    ['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(out)], timeout=15))['streams']
                self.assertEqual({s['codec_type'] for s in streams}, {'audio','video'})
                self.assertEqual(next(s['nb_frames'] for s in streams if s['codec_type']=='video'), '24')
            finally:
                editor.close()
