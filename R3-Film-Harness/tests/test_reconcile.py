"""Offline interrupted batches. Files are byte fixtures and SSH/rsync are stand-ins."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import unittest
from unittest.mock import patch

import test_harness as fixtures
import batch
import film
import remote
import review
import worker


class Recovery(fixtures.Project):
    def setUp(self):
        super().setUp()
        home=patch.dict(os.environ,HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)
        self.attach()
        self.project['clips'].append(dict(self.clip,id='c02',seed=4))
        self.save()
        self.ids=['c01','c02']
        self.cfg=dict(workers=str(fixtures.HARNESS/'renderer'),video={})
        self.spec=batch.manifest(self.root,self.project,self.ids,0,self.cfg)
        self.key=worker.fingerprint(self.spec)[:16]
        self.job=self.root/'batches'/self.key
        worker.write(self.job/'approved.json',self.spec)
        self.state=self.job/'state.json'
        worker.write(self.state,dict(status='working',current='c01'))
        self.client=self.root/'mirror'
        worker.write(self.client/'film.json',self.project)
        worker.write(self.client/'.uploaded.json',dict(sha=worker.digest(self.client/'film.json')))
        profile=self.root/'fake-profile.json'
        worker.write(profile,dict(host='fake',base='/offline',script='/offline/film.py'))
        config=patch.object(remote,'PROFILE',profile)
        config.start()
        self.addCleanup(config.stop)

    def take(self,index):
        clip=self.project['clips'][index]
        plan,request,_,folder=film.get_takes(self.root,self.project,clip,self.cfg)
        worker.write(folder/'request.json',request)
        worker.write(folder/'binding.json',plan)
        media=folder/'native.mp4'
        media.write_bytes(clip['id'].encode())
        worker.write(folder/'receipt.json',dict(sha256=worker.digest(media),
            request_sha256=worker.fingerprint(request),facts={}))
        return folder

    def wait(self,key=None):
        t=self.cli('wait',key or self.key,'--timeout','0','--proof')
        self.assertEqual(t.returncode,0,t.stderr)
        return json.loads(t.stdout)[key or self.key]

    def test_after_receipt_before_batch_update(self):
        f=self.take(0)
        original=self.state.read_bytes()
        info=self.wait()
        self.assertEqual(info['status'],'interrupted')
        self.assertEqual(info['recovered'],['c01'])
        self.assertEqual(info['remaining'],['c02'])
        self.assertEqual(info['takes'],dict(c01=f.name))
        self.assertEqual(list(info['proof']['receipts']),['c01'])
        self.assertEqual(self.wait(),info)
        self.assertEqual(self.state.read_bytes(),original)
        self.assertFalse((self.root/'decisions.jsonl').exists())

    def test_committed_binding_survives_a_compiler_change(self):
        self.take(0)
        with patch('direct.compile_clip',side_effect=AssertionError('do not recompile')):
            _,state=batch.snapshot(self.job,recover=True)
            self.assertEqual(state['recovered'],['c01'])
            proof=batch.attestation(self.job,state,transfer=True)
            self.assertEqual(proof['expected']['c02'][1],self.spec['bindings']['c02'])

    def test_old_visual_summary_is_verified_only_for_playback(self):
        # The earliest compiler stored setup text in intent. Modern plans
        # deliberately don't send editorial intent in the spoken request.
        original=self.project['clips'][0]
        old=dict(original)
        old.pop('setup',None)
        historical=dict(old,setup=old['intent'])
        p=fixtures.direct.compile_clip(self.project,historical)
        self.assertNotIn(old['intent'],fixtures.direct.compile_clip(self.project,old)['prompt'])
        s=dict(film=self.project)
        self.assertTrue(batch._matches_approval(s,old,'x',p))
        self.assertFalse(batch._matches_approval(s,dict(old,intent='different'),'x',p))
        self.assertFalse(batch._matches_approval(s,dict(old,setup='different'),'x',p))
        self.assertFalse(batch._matches_approval(self.spec,old,'x',p))

    def test_active_job_is_never_reconciled(self):
        self.take(0)
        with (self.job/'active.lock').open('a') as lock:
            self.assertTrue(batch.acquire(lock))
            info=self.wait()
            self.assertTrue(info['active'])
            self.assertNotIn('proof',info)
            self.assertNotIn('recovered',info)
            with patch.object(batch.time,'sleep',side_effect=AssertionError('delayed missing key')), \
                    self.assertRaises(FileNotFoundError):
                batch.wait(self.root,[self.key,'missing'],20)
        self.assertEqual(self.wait()['remaining'],['c02'])

    def test_exact_take_and_request_and_bytes(self):
        f=self.take(0)
        (f/'native.mp4').write_bytes(b'changed')
        self.assertEqual(self.wait()['unconfirmed'],['c01'])
        self.take(0)
        request=worker.load(f/'request.json')
        request['conditions'][0]['sha256']='f'*64
        worker.write(f/'request.json',request)
        worker.write(f/'receipt.json',dict(worker.load(f/'receipt.json'),
            request_sha256=worker.fingerprint(request)))
        review.resolve(self.root,'c01')
        self.assertEqual(self.wait()['proof']['receipts'],{})
        self.take(0)
        worker.write(f/'binding.json',dict(worker.load(f/'binding.json'),images=[]))
        self.assertEqual(self.wait()['unconfirmed'],['c01'])
        f.rename(f.with_name('fedcba0987654321'))
        self.assertEqual(self.wait()['remaining'],self.ids)

    def test_old_complete_batch_needs_exact_list_and_matching_files(self):
        folder=self.take(0)
        self.take(1)
        spec={k:v for k,v in self.spec.items() if k not in ('requests','bindings')}
        key=worker.fingerprint(spec)[:16]
        old=self.job.with_name(key)
        worker.write(old/'approved.json',spec)
        state=old/'state.json'
        worker.write(state,dict(status='finished',saved=self.ids))
        original=state.read_bytes()
        proof=self.wait(key)
        self.assertTrue(proof['verified_legacy'])
        self.assertEqual(proof['takes']['c01'],folder.name)
        self.assertEqual(state.read_bytes(),original)
        for ids in [self.ids[::-1],self.ids[:1],[]]:
            worker.write(state,dict(status='finished',saved=ids))
            self.assertNotEqual(self.cli('wait',key,'--proof','--timeout','0').returncode,0)
        worker.write(state,dict(status='finished',saved=self.ids))
        (folder/'native.mp4').write_bytes(b'wrong')
        self.assertNotEqual(self.cli('wait',key,'--proof','--timeout','0').returncode,0)

    def test_only_recorded_takes_on_legacy_manifest(self):
        f=self.take(0)
        self.take(1)
        del self.spec['requests']
        key=worker.fingerprint(self.spec)[:16]
        old=self.job.with_name(key)
        worker.write(old/'approved.json',self.spec)
        worker.write(old/'state.json',dict(status='working',saved=['c01'],takes=dict(c01=f.name)))
        self.assertEqual(self.wait(key)['remaining'],['c02'])
        self.assertEqual(self.wait(key)['saved'],['c01'])

    def test_damaged_manifest_or_mismatched_take_cannot_authorize_transfer(self):
        self.take(0)
        worker.write(self.state,dict(status='working',saved=['c01'],takes=dict(c01='f'*16)))
        self.assertNotEqual(self.cli('wait',self.key,'--timeout','0','--proof').returncode,0)
        worker.write(self.job/'approved.json',dict(self.spec,gpu=1))
        self.assertNotEqual(self.cli('wait',self.key,'--timeout','0','--proof').returncode,0)
        self.assertIn('reconcile_error',json.loads(self.cli('wait',self.key,'--timeout','0').stdout)[self.key])

    def test_explicit_retry_reuses_exact_existing_takes(self):
        self.take(0)
        with patch.object(batch,'runtime',return_value=self.cfg), \
                patch.object(worker,'command',side_effect=RuntimeError('offline')) as attempts, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(batch.run_batch(self.root,self.key),1)
            self.assertEqual(attempts.call_count,1)
            self.assertEqual(self.wait()['remaining'],['c02'])
            before=json.loads(self.cli('brief').stdout)
            self.assertEqual(before['reconcile_batches'],[self.key])
            self.assertNotIn('c02',before['proposed'])
            self.take(1)
            result=self.wait()
            self.assertEqual(result['status'],'needs review')
            self.assertEqual(result['remaining'],[])
            self.assertEqual(result['recovered'],['c02'])
            self.assertNotIn('reconcile_batches',json.loads(self.cli('brief').stdout))
            self.assertEqual(batch.run_batch(self.root,self.key),0)
            self.assertEqual(attempts.call_count,1)

    def transport(self,argv,**kwargs):
        if argv[0]=='ssh':
            parts=shlex.split(argv[-1])
            self.assertIn('wait',parts)
            self.assertIn('--proof',parts)
            keys=parts[parts.index('wait')+1:parts.index('--timeout')]
            out=io.StringIO()
            with contextlib.redirect_stdout(out):
                batch.wait(self.root,keys,0,True)
            return subprocess.CompletedProcess(argv,0,out.getvalue())
        self.assertEqual(argv[0],'rsync')
        src=self.root/'takes'/argv[-2].split('/takes/')[1]
        for name in ('native.mp4','request.json','receipt.json','binding.json','evidence.json','frames.jpg','listen.wav'):
            if (src/name).is_file(): shutil.copyfile(src/name,Path(argv[-1])/name)
        return subprocess.CompletedProcess(argv,0)

    def collect(self,key,transport=None):
        out=io.StringIO()
        with patch.object(subprocess,'run',side_effect=transport or self.transport), contextlib.redirect_stdout(out):
            remote.main(self.client,'collect',key,'--timeout','0')
        return json.loads(out.getvalue())[key]

    def pending(self):
        p=self.client/'.pending'/(self.key+'.json')
        worker.write(p,dict(ids=self.ids,board=worker.fingerprint(self.spec['film'])))
        return p

    def retry(self):
        second=self.take(1)
        spec=batch.manifest(self.root,self.project,['c02'],0,self.cfg)
        key=worker.fingerprint(spec)[:16]
        job=self.root/'batches'/key
        worker.write(job/'approved.json',spec)
        worker.write(job/'state.json',dict(status='finished',saved=['c02'],takes=dict(c02=second.name)))
        worker.write(self.client/'.pending'/(key+'.json'),dict(ids=['c02'],board=worker.fingerprint(spec['film'])))
        return key

    def test_later_partial_retry_retires_prior_pending_without_duplicate_download(self):
        self.take(0)
        pending=self.pending()
        calls=[]
        def transport(argv,**kw):
            calls.append(argv[0])
            return self.transport(argv,**kw)
        self.collect(self.key,transport)
        self.assertEqual(worker.load(pending)['remaining'],['c02'])
        retry=self.retry()
        self.collect(retry,transport)
        self.assertFalse(pending.exists())
        self.assertEqual(self.collect(self.key,transport)['remaining'],[])
        self.assertEqual(calls.count('rsync'),2)
        self.assertEqual(calls.count('ssh'),3)
        for cid in self.ids: review.resolve(self.client,cid)

    def test_new_batch_first_requires_legacy_proof_and_only_transfers_each_take_once(self):
        self.take(0)
        pending=self.pending()
        worker.write(pending,dict(worker.load(pending),remaining=['c02']))
        retry=self.retry()
        with patch.object(subprocess,'run',side_effect=self.transport) as runner,contextlib.redirect_stdout(io.StringIO()):
            remote.main(self.client,'collect',retry,'--timeout','0')
            self.assertTrue(pending.exists())
            remote.main(self.client,'collect',retry,self.key,'--timeout','0')
            remote.main(self.client,'collect',self.key,retry,'--timeout','0')
        self.assertFalse(pending.exists())
        self.assertEqual(sum(call.args[0][0]=='rsync' for call in runner.call_args_list),2)
        for cid in self.ids: review.resolve(self.client,cid)

    def test_different_seed_cannot_close_old_batch(self):
        self.take(0)
        pending=self.pending()
        self.collect(self.key)
        self.project['clips'][1]['seed']+=1
        self.collect(self.retry())
        self.assertEqual(worker.load(pending)['remaining'],['c02'])
        self.assertEqual(self.collect(self.key)['remaining'],['c02'])

    def test_retry_rechecks_previously_received_original(self):
        self.take(0)
        pending=self.pending()
        self.collect(self.key)
        original=review.resolve(self.client,'c01')[0]/'native.mp4'
        original.write_bytes(b'local edit')
        self.collect(self.retry())
        self.assertTrue(pending.is_file())
        self.assertEqual(worker.load(pending)['remaining'],['c01'])
        self.assertEqual(original.read_bytes(),b'local edit')
        review.resolve(self.client,'c02')

    def test_collect_partial_retries_and_preserves_local_evidence(self):
        pending=self.pending()
        f=self.take(0)
        worker.write(f/'evidence.json',dict(text='remote'))
        worker.write(self.state,dict(status='needs review',failed=['c02']))
        self.assertEqual(self.collect(self.key)['remaining'],['c02'])
        self.assertEqual(worker.load(pending)['remaining'],['c02'])
        self.assertEqual(worker.load(pending)['ids'],self.ids)
        found=review.resolve(self.client,'c01')[0]
        worker.write(found/'evidence.json',dict(text='local'))
        self.take(1)
        result=self.collect(self.key)
        self.assertEqual(result['kept_local_evidence'],['c01'])
        self.assertEqual(worker.load(found/'evidence.json')['text'],'local')
        self.assertEqual(result['remaining'],[])
        self.assertFalse(pending.exists())
        review.resolve(self.client,'c02')

    def test_mismatched_local_media_is_preserved(self):
        pending=self.pending()
        f=self.take(0)
        worker.write(self.state,dict(status='needs review',saved=['c01'],takes=dict(c01=f.name)))
        dst=self.client/f.relative_to(self.root)
        dst.mkdir(parents=True)
        media=dst/'native.mp4'
        media.write_bytes(b'private')
        with self.assertRaisesRegex(ValueError,'Kept local'):
            self.collect(self.key)
        self.assertEqual(media.read_bytes(),b'private')
        self.assertTrue(pending.exists())
        self.assertFalse((dst/'receipt.json').exists())

    def test_bad_download_cannot_commit(self):
        f=self.take(0)
        worker.write(self.state,dict(status='needs review',saved=['c01'],takes=dict(c01=f.name)))
        pending=self.pending()
        def broken(argv,**kw):
            result=self.transport(argv,**kw)
            if argv[0]=='rsync': (Path(argv[-1])/'native.mp4').write_bytes(b'incomplete')
            return result
        with self.assertRaisesRegex(ValueError,'Changed media'):
            self.collect(self.key,broken)
        self.assertTrue(pending.exists())
        self.assertFalse((self.client/'takes').exists())
        self.assertFalse(list(self.client.glob('.receiving-*')))

    @unittest.skipUnless(shutil.which('rsync'),'needs rsync, using local paths only')
    def test_local_rsync_reconnect_and_conflict(self):
        f=self.take(0)
        proof=self.wait()['proof']['receipts']['c01']
        args=(self.client,['/no-ssh'],str(self.root),'c01',f.name,proof)
        remote.receive(*args)
        remote.receive(*args)
        folder=review.resolve(self.client,'c01')[0]
        (folder/'native.mp4').write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'Kept local'):
            remote.receive(*args)
        self.assertEqual((folder/'native.mp4').read_bytes(),b'new')

    def test_inconsistent_intent_never_starts_a_download(self):
        self.take(0)
        pending=self.pending()
        worker.write(pending,dict(worker.load(pending),board='unknown'))
        with patch.object(remote,'receive') as receive, self.assertRaisesRegex(ValueError,'manifest'):
            self.collect(self.key)
        receive.assert_not_called()
        self.assertTrue(pending.exists())

    def test_ticket_survives_lost_reply_and_does_not_merge_same_board(self):
        tickets=[]
        def lost(argv,**kw):
            self.assertEqual(argv[0],'ssh')
            ticket=re.search(r'R3_SUBMISSION=(submission-[0-9a-f]{16})',argv[-1])[1]
            self.assertTrue((self.client/'.pending'/(ticket+'.json')).is_file())
            tickets.append(ticket)
            with patch.dict(os.environ,R3_SUBMISSION=ticket), patch.object(batch,'runtime',return_value=self.cfg), \
                    patch.object(subprocess,'Popen'),contextlib.redirect_stdout(io.StringIO()):
                batch.launch(self.root,self.project,self.ids,len(tickets)-1)
            raise OSError('lost reply')
        with patch.object(subprocess,'run',side_effect=lost):
            for gpu in ('0','1'):
                with self.assertRaises(OSError):
                    remote.main(self.client,'queue','--gpu',gpu,*self.ids)
        self.assertNotEqual(tickets[0],tickets[1])
        self.assertEqual(batch.locate(self.root,tickets[0]),self.job)
        self.assertNotEqual(batch.locate(self.root,tickets[1]),self.job)
        self.take(0)
        self.take(1)
        self.assertEqual(self.wait(tickets[0])['batch_key'],self.key)
        self.assertEqual(self.collect(tickets[0])['batch_key'],self.key)
        self.assertEqual(self.collect(tickets[0])['batch_key'],self.key)
        self.assertEqual([p.stem for p in (self.client/'.pending').glob('*.json')],[tickets[1]])
        (self.job/tickets[1]).touch()
        with self.assertRaisesRegex(ValueError,'Unconfirmed'):
            self.collect(tickets[1])
        with self.assertRaisesRegex(ValueError,'Unconfirmed'):
            self.collect('submission-0000000000000000')
