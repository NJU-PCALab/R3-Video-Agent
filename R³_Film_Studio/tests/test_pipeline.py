"""Offline launch checks. All projects and credentials are temporary."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / package) for package in ('.', 'agent', 'studio')]
import configure
import llm_settings
import manifest
import production
import staged_worker
import staging
from catalog import Catalog
from lite import asset_lifecycle, binding_contract, production_camera, production_story
from lite.h3_defaults import new_run_config
from lite.media import Media
from lite.storage import Store, Stopped, Pending


class PipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name).resolve()
        env = patch.dict(os.environ, FILM_STUDIO_DATA=str(self.state), FILM_STUDIO_GPU='0',
                         FILM_STUDIO_TEMPLATE=str(self.state/'runtime.json'))
        env.start()
        self.addCleanup(env.stop)
        settings = configure.load(ROOT/'config/local.example.json')
        fake = self.state/'src'
        shutil.copytree(ROOT/'config', fake/'config')
        (fake/'workers').mkdir()
        with patch.object(configure, 'ROOT', fake), patch.object(configure, 'validate', return_value='0'*64):
            path = configure.install(settings, self.state, 0)
        cfg = configure.load(path)
        cfg['production_root'] = str(ROOT/'workers')
        configure.save(path, cfg)
        self.prod = production.Production(self.state, production.server_settings(ROOT))
        llm_settings.update(self.state, dict(provider='gemini', key='offline-placeholder', model='gemini-test'))
        self.input = dict(title='Example', prompt='A silent scene.', writer_api='gemini',
                          cast_api='gemini', visual_api='gemini')

    def prepare(self, name, seconds=120, aspect='16:9', full=False, staged=False):
        spec = production.source_input(dict(self.input, seconds=seconds, aspect=aspect, full_preflight=full))
        profile = self.prod.staged_profile('local') if staged else self.prod.auto_profile('local', full)
        profile = llm_settings.pin(self.state, profile, spec)
        work, run = self.state/name, self.state/'runs'/name
        work.mkdir()
        run.mkdir(parents=True)
        cfg = production.prepare_config(work, run, spec, profile)
        production.apply_cast(cfg, {'Actor': 'An adult in a blue coat.'})
        self.assertNotIn('offline-placeholder', str(cfg))
        asset_lifecycle.admit_entry(cfg, new_story=True)
        self.assertTrue(asset_lifecycle.verify_runtime(cfg))
        self.assertTrue(production_story.enabled(cfg) and production_camera.enabled(cfg))
        self.assertTrue(binding_contract.enabled(cfg))
        self.assertEqual(cfg['target_seconds'], seconds)
        self.assertEqual(cfg['video_aspect_ratio'], aspect)
        self.assertEqual(bool(cfg.get('studio_full_preflight')), full)
        return run, cfg

    def test_first_request_and_rate_reservation(self):
        from lite.providers import Models
        run, cfg = self.prepare('rates')
        models = Models(Store(run), cfg)
        for provider in ('gemini', 'glm', 'doubao'):
            slot = self.state/'rate'/(provider+'.json')
            self.assertEqual(configure.load(slot)['next_allowed_at'], 0)
            models._wait_rate(provider)
            deadline = configure.load(slot)['next_allowed_at']
            self.assertGreater(deadline, 0)
            configure.initialize_rates(self.state/'rate')
            self.assertEqual(configure.load(slot)['next_allowed_at'], deadline)

    def test_probe_isolated_from_production(self):
        from tools.probe_audio_runtime import probe_config, PROBES
        from lite.task_parameters import admission
        from workers.scripts.avh_model_worker import gpu_lock_paths
        runtime = configure.load(self.state/'runtime.json')
        probe = probe_config(runtime)
        self.assertTrue(admission(probe, 0))
        self.assertFalse(admission(probe, 1))
        self.assertEqual(probe['audio_provider']['voice_design_backend'], 'local_tts')
        self.assertEqual(runtime['audio_provider']['voice_design_backend'], 'pika6_portrait')
        for item in PROBES.values():
            asset_lifecycle.calibration_spec(item, probe)
        self.assertFalse(self.prod.options()['enabled'])
        receipt = Path(runtime['audio_provider']['readiness'])
        receipt.parent.mkdir()
        configure.save(receipt, dict(runtime_ready=True))
        self.assertTrue(self.prod.options()['enabled'])
        _, cfg = self.prepare('check')
        self.assertEqual(gpu_lock_paths('0', cfg['gpu_lock_dir']), [Path(cfg['audio_provider']['lock_file'])])
        self.assertIn(self.state, Path(cfg['audio_provider']['lock_file']).parents)

    def test_profiles(self):
        manifest.verify()
        for i, seconds in enumerate((30, 120, 180, 600)):
            with self.subTest(seconds=seconds):
                run, cfg = self.prepare('job'+str(i), seconds, '9:16' if i%2 else '16:9',
                                        full=i==1, staged=i==2)
                with new_run_config(cfg, run) as pinned:
                    self.assertTrue(pinned['shooting_director'] and pinned['director_handoff'])
                    from lite.agent import FilmAgent
                    from lite.providers import Models
                    store = Store(run)
                    media = Media(store, pinned)
                    (run/'source.txt').write_bytes((self.state/run.name/'source.md').read_bytes())
                    agent = FilmAgent(store, Models(store, pinned), media, pinned)
                    self.assertTrue(agent.feedback_enabled)
                    model = media.h3
                    self.assertEqual(model.effective_config('ref2va').inference_steps, 6)
                    self.assertEqual(model.effective_config('ref2va', has_visual_reference=False).inference_steps, 8)
                    self.assertEqual(model.effective_config('fl2va').inference_steps, 8)

    def test_gpu_mismatch_fails_before_submission(self):
        _, cfg = self.prepare('device')
        cfg['image_provider']['device'] = 1
        with self.assertRaises(Pending):
            asset_lifecycle.admit_entry(cfg, new_story=True)

    def test_validation_stops_before_dispatch(self):
        run, cfg = self.prepare('boundary')
        cfg['studio_validate_only'] = True
        media = Media(Store(run), cfg)
        clip = dict(id="c1", seconds=6, dialogue=[], visible_roles=[], character_stage_bindings={},
                    action='A sheet of paper slides into the tray.', references=[],
                    action_beats=[dict(action="The sheet falls.", visible_result="The sheet rests flat.")],
                    render_spec=dict(action='A single sheet of paper slides into the tray.',
                                     camera='Fixed close-up of the tray.', sound='Dry paper rustle.'))
        caption, binding = binding_contract.compile(clip, [], cfg, {'clips':[clip]})
        with patch.object(media, 'sample_h3', side_effect=AssertionError('GPU dispatch')), self.assertRaises(Stopped):
            media.render('trial', caption, 6, [], 1, dialogue_source=clip, binding=binding)
        record = configure.load(run/'artifacts/validated_first_request.json')
        self.assertFalse(record['submitted'])
        self.assertEqual(record['request']['prompt'], caption)

    def test_drafts_and_staged_prompts(self):
        staged = staging.StagedProjects(self.state, self.prod)
        prompts = staged_worker.default_prompts(self.prod, 'local')
        self.assertEqual(set(prompts), set(staging.STAGES))
        row = staged.create({**self.input, 'full_preflight':True})
        self.assertFalse(row['input'].get('full_preflight'))
        self.assertTrue(row['stages'])
        data = dict(self.input, submission='reusable_draft_key')
        result = self.prod.create(data)
        self.assertEqual(result['id'], self.prod.create(data)['id'])
        with self.assertRaises(RuntimeError):
            self.prod.create({**data, 'title':'Changed'})

    def test_library_isolation(self):
        library = Catalog.from_server(ROOT, self.state/'jobs')
        self.assertEqual(library.list(), [])
        for name, status in [('test1','completed'),('test2','failed'),('test3','running')]:
            run = self.state/'runs'/name
            (run/'delivery').mkdir(parents=True)
            configure.save(run/'state.json',dict(status=status,plan=dict(title=name)))
            (run/'delivery/final.mp4').write_bytes(b'synthetic')
        library = Catalog.from_server(ROOT,self.state/'jobs')
        rows = library.screening_library()
        self.assertEqual([x['id'] for x in rows], ['test1'])
        self.assertIsNotNone(library.detail('test1'))
        self.assertIsNone(library.resolve_for('test2', rows[0]['final']))
        self.assertTrue(library.resolve_for('test1',rows[0]['final']))
        self.assertFalse(library._file(self.state, ROOT/'README.md', {'.md'}))
