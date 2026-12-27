"""Offline journal recovery, including independent writers and interrupted commits."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HARNESS=Path(__file__).resolve().parents[1]/'harness'
sys.path.insert(0,str(HARNESS/'scripts'))
import cut

ROW=b'{"op":"remember","clip":"c01","note":"first"}'

class Journal(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='film journal ')
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'decisions.jsonl'

    def test_missing_and_clean_are_read_only(self):
        for apply in (False,True):
            self.assertEqual(cut.recover_journal(self.root,apply),dict(status='clean',records=0))
        self.assertFalse(list(self.root.iterdir()))
        self.path.write_bytes(ROW)
        original=self.path.stat()
        self.assertEqual(cut.recover_journal(self.root,True),dict(status='clean',records=1))
        self.assertEqual(self.path.stat().st_ino,original.st_ino)
        self.assertEqual(self.path.stat().st_mtime_ns,original.st_mtime_ns)
        self.assertEqual(self.path.read_bytes(),ROW)
        self.assertEqual(list(self.root.iterdir()),[self.path])

    def test_append_without_newline_and_unicode_note(self):
        self.path.write_bytes(ROW)
        event=cut.record(self.root,'remember','c01','动作\u2028声音\u0085对白\n接缝')
        self.assertTrue(self.path.read_bytes().startswith(ROW+b'\n{'))
        self.assertEqual(cut.history(self.root),[json.loads(ROW),event])

    def test_cli_works_without_a_plan(self):
        cmd=[sys.executable,'-B',str(HARNESS/'scripts'/'film.py'),str(self.root),'recover-log']
        data=ROW+b'\n{"op":'
        self.path.write_bytes(data)
        preview=json.loads(subprocess.check_output(cmd,timeout=12))
        self.assertEqual(preview['status'],'recoverable')
        self.assertEqual(self.path.read_bytes(),data)
        result=json.loads(subprocess.check_output([*cmd,'--apply'],timeout=12))
        self.assertEqual((self.root/result['backup']).read_bytes(),data)
        self.assertEqual(self.path.read_bytes(),ROW+b'\n')

    def test_tail_requires_explicit_recovery_and_backup(self):
        prefix=ROW+b'\r\n\n'
        tail=b'{"note":"\xe4\xb8'
        self.path.write_bytes(prefix+tail)
        self.path.chmod(0o640)
        with self.assertRaisesRegex(ValueError,r'decisions.jsonl line 3.*recover-log'):
            cut.history(self.root)
        with self.assertRaises(ValueError):
            cut.record(self.root,'remember','c01','must not append')
        plan=cut.recover_journal(self.root)
        self.assertEqual(plan,dict(status='recoverable',records=1,line=3,tail_bytes=len(tail)))
        self.assertEqual(list(self.root.iterdir()),[self.path])
        self.assertEqual(self.path.read_bytes(),prefix+tail)
        result=cut.recover_journal(self.root,apply=True)
        self.assertEqual(result['status'],'recovered')
        backup=self.root/result['backup']
        self.assertEqual(backup.read_bytes(),prefix+tail)
        self.assertEqual(backup.stat().st_mode&0o777,0o600)
        self.assertEqual(self.path.read_bytes(),prefix)
        self.assertEqual(self.path.stat().st_mode&0o777,0o640)
        cut.record(self.root,'remember','c01','new')
        self.assertEqual([e['note'] for e in cut.history(self.root)],['first','new'])
        self.assertEqual(cut.recover_journal(self.root,True)['status'],'clean')
        self.assertEqual(backup.read_bytes(),prefix+tail)

    def test_refuse_interior_damage_and_joined_records(self):
        for data in (ROW+b'\n{"op":\n\n'+ROW,ROW+ROW,ROW+b'{"note":"\xe4',b'{"op":'+ROW,ROW+b'\n[]'):
            with self.subTest(data=data):
                self.path.write_bytes(data)
                for apply in (False,True):
                    with self.assertRaisesRegex(ValueError,'manually'):
                        cut.recover_journal(self.root,apply)
                self.assertEqual(self.path.read_bytes(),data)
                self.assertEqual(list(self.root.iterdir()),[self.path])

    def test_interrupted_repair_keeps_original(self):
        data=ROW+b'\n{"op":'
        self.path.write_bytes(data)
        # Older pathlib releases cache os.replace on the accessor. Patch the invoked method.
        for owner,operation in ((os,'link'),(type(self.path),'replace')):
            with self.subTest(operation=operation), patch.object(owner,operation,side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError,'interrupted'):
                    cut.recover_journal(self.root,True)
            self.assertEqual(self.path.read_bytes(),data)
        backups=list(self.root.glob('*.bak'))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_bytes(),data)
        self.assertNotEqual(cut.recover_journal(self.root,True)['backup'],backups[0].name)

    def test_external_change_during_recovery(self):
        data=ROW+b'\n{"op":'
        self.path.write_bytes(data)
        real_link=os.link
        def external_writer(original,backup):
            real_link(original,backup)
            self.path.write_bytes(ROW+b'\n'+ROW)
        with patch.object(os,'link',side_effect=external_writer):
            with self.assertRaisesRegex(ValueError,'changed during recovery'):
                cut.recover_journal(self.root,True)
        self.assertEqual(self.path.read_bytes(),ROW+b'\n'+ROW)
        self.assertEqual(next(self.root.glob('*.bak')).read_bytes(),data)

    def test_concurrent_repair_and_multiprocess_append(self):
        self.path.write_bytes(ROW+b'\n{')
        (self.root/'film.json').write_bytes((HARNESS/'assets'/'example.json').read_bytes())
        def append(i):
            subprocess.run([sys.executable,'-B',str(HARNESS/'scripts'/'film.py'),str(self.root),
                'note','remember','c01',str(i)],check=True,capture_output=True,timeout=12)
        with ThreadPoolExecutor(max_workers=6) as pool:
            repairs=list(pool.map(lambda _:cut.recover_journal(self.root,True),range(6)))
            self.assertEqual(sum(r['status']=='recovered' for r in repairs),1)
            self.path.write_bytes(ROW)
            list(pool.map(append,range(12)))
        notes=[e['note'] for e in cut.history(self.root)]
        self.assertCountEqual(notes,['first']+list(map(str,range(12))))
