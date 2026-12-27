"""Offline handoff after an interrupted request is superseded by a verified edit."""
import json
import test_harness as fixtures
import batch
import cut
import film
import worker


class PriorBatches(fixtures.Project):
    def setUp(self):
        super().setUp()
        self.attach()
        self.cfg=dict(workers=str(fixtures.HARNESS/'renderer'),video={})
        self.job=self.interrupt(batch.manifest(self.root,self.project,['c01'],0,self.cfg))
        self.previous=worker.load(self.job/'approved.json')
        self.clip['seed']+=1
        self.save()

    def interrupt(self,spec):
        job=self.root/'batches'/worker.fingerprint(spec)[:16]
        worker.write(job/'approved.json',spec)
        worker.write(job/'state.json',dict(status='working',current='c01'))
        return job

    def replacement(self):
        plan,request,_,folder=film.get_takes(self.root,self.project,self.clip,self.cfg)
        worker.write(folder/'binding.json',plan)
        worker.write(folder/'request.json',request)
        media=folder/'native.mp4'
        media.write_bytes(b'local replacement fixture')
        worker.write(folder/'receipt.json',dict(sha256=worker.digest(media),
            request_sha256=worker.fingerprint(request),facts={'video_seconds':9}))
        cut.select(self.root,'c01/'+folder.name,'verified new choice')
        return media

    def brief(self,*args):
        result=self.cli('brief',*args)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_verified_new_selection_no_longer_masked(self):
        state=self.job/'state.json'
        original=state.read_bytes()
        self.assertEqual(self.brief()['next'],'reconcile')
        media=self.replacement()
        result=self.brief()
        self.assertEqual(result['prior_unresolved'],[self.job.name])
        self.assertNotIn('reconcile_batches',result)
        self.assertEqual(result['next'],'export')
        self.assertEqual(state.read_bytes(),original)
        media.write_bytes(b'corrupt replacement')
        self.assertEqual(self.brief()['reconcile_batches'],[self.job.name])

    def test_active_or_unverifiable_job_still_requires_reconciliation(self):
        self.replacement()
        with (self.job/'active.lock').open('a') as lock:
            self.assertTrue(batch.acquire(lock))
            self.assertEqual(self.brief()['reconcile_batches'],[self.job.name])
        worker.write(self.job/'approved.json',dict(self.previous,gpu=99))
        self.assertEqual(self.brief()['next'],'reconcile')

    def test_removed_clip_and_pending_tickets_have_distinct_counts(self):
        self.clip['id']='c02'
        self.save()
        self.interrupt(dict(self.previous,gpu=1))
        result=self.brief('--limit','1')
        self.assertEqual(result['proposed'],['c02'])
        self.assertEqual(result['more_prior'],1)
        self.assertNotIn('reconcile_batches',result)
        for i in range(3):
            worker.write(self.root/'.pending'/f'submission-{i:016x}.json',dict(ids=['c02']))
        result=self.brief('--limit','1')
        self.assertEqual(result['next'],'reconcile')
        self.assertEqual(result['proposed'],[])
        self.assertEqual(len(result['reconcile_batches']),1)
        self.assertEqual(result['more_batches'],2)
        self.assertEqual(result['more_prior'],1)
