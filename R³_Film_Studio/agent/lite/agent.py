from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import time

from . import review_impact, asset_fallback
from . import production_camera, drama, drama_score, prompts, film_style
from . import content, production_story, production_board, production_assets, wardrobe_continuity, production_restage
from . import closed_loop, asset_actions, evidence_policy, decision_contract, attempt_budget, applicability
from . import character_stages, shot_policy, binding_contract, speech_contract, duration_budget, asset_lifecycle
from . import task_parameters, voice_lineage, completion_flow, completion_plan, completion_review, director_plan
from .assets import AssetRegistry, generator, reference_labels, select_references
from .audio_parameters import AudioParameterError, parameter_signature
from .memory import ExperienceMemory
from .review import ReviewPanel, enabled as feedback_enabled, visual_frames
from .storage import (DIMENSIONS, Pending, RuntimeUnavailable, Unavailable, candidate_quality, clips, read,
                      review_scores, seconds, sha, validate_video_review, write, key)


class FilmAgent:
    def __init__(self, store, models, media, config):
        shot_policy.validate_config(config)
        self.s, self.models, self.media, self.config = store, models, media, config
        self.source = (store.run / 'source.txt').read_text()
        self.film_visual_style = film_style.resolve(config,(store.run / 'source.txt').read_bytes().decode('utf-8'))
        self.guide = (Path(config['lite_root']) / 'resources/ref-en.txt').read_text()
        self.registry = AssetRegistry(store)
        self.registry.lifecycle_config = config
        self.memory = ExperienceMemory(store, config)
        self.feedback_enabled = feedback_enabled(config)

    def prompt(self, value, *, director_layout=False):
        addition = '''\n生成绑定契约：另返回render_spec:{opening,action,camera,closing}，非对白render_spec只用英语写具体表演与摄影，不写任何Subject/Picture/Audio标签或S1，不在这些字段引用完整台词。返回dialogue_timeline与原剧本同序，每项speaker/start_s/end_s/on_screen_or_offscreen，句末至少留0.5秒收尾。宿主从真实参考编译标签与唯一对白，原caption仅存档。不能以缩短镜头掩盖重复/缺尾。''' if binding_contract.enabled(self.config) else ''
        if duration_budget.enabled(self.config):
            budget = (f'\nShort-story hard limit: actual selected prefix plus all future shots <={self.config["max_final_seconds"]:g} seconds at 24fps. '
                      if task_parameters.enabled(self.config) else '\nShort-story hard limit: target 150 seconds, initial plan 135-150 seconds; actual selected prefix plus all future shots <=180 seconds at 24fps. ')
            value += budget+'Preserve complete dialogue and ending. Do not add replay events. Use these exact canonical speaking roles and canonical image/voice identity anchors. Predeclared same-person stage child image IDs are allowed only through character_reference_stages; they do not create a new person or candidate budget. Canonical identity anchors: '+json.dumps(self.config['generation_contract']['cast'],ensure_ascii=False)
            if any(role.get('voice_asset_id') is None for role in self.config['generation_contract']['cast'].values()):
                value += '\nCanonical roles with voice_asset_id:null are non-speaking. Keep their visual references and assign them no dialogue or voice assets.'
        content_policy = prompts.CONTENT_POLICY_EVIDENCE if content.enabled(self.config) else ''
        if self.config.get('industrial_production', {}).get('multishot'):
            content_policy = content_policy.replace(
                '每clip是一个4至15秒的完整生成片段，可包含经编排的机位切换',
                '每clip是一个4至15秒的完整生成片段，遵循导演批准的机位和对白切点')
            value = value.replace(
                '每个独立生成clip内一个完整镜头，不写多段Shot或跨场蒙太奇；若使用六段Ref2VA格式，detailed_description只写单镜头的连续时间安排。',
                '每个生成片段遵循已批准的机位计划。多机位片段逐镜规划具体构图和切点，保留逐镜对白归属。单机位片段保持拍摄连续。')
        return task_parameters.prompt(value + shot_policy.instructions(self.config, director_layout=director_layout) + shot_policy.contract_instructions(self.config) + character_stages.instructions(self.config) + content_policy + (prompts.SINGLE_SOURCE_DIALOGUE if evidence_policy.enabled(self.config) else '') + ('' if director_layout else addition), self.config)

    def screenplay_prompt(self, value):
        if drama.active(self.config):
            value += drama.WRITING
        industrial = production_story.enabled(self.config)
        if not industrial and not task_parameters.longform(self.config):
            return self.prompt(value)
        if industrial:
            value += ('\nWork at screenplay scene level with at most 16 scenes. Each scene can span several generated clips. '
                      'Preserve source scene timings and the film duration goal. Leave clip lengths, camera coverage, '
                      'render specifications, reference bindings and dialogue timecodes to the director.')
        cast = self.config.get('generation_contract', {}).get('cast', {})
        roles = {name: {'description': spec.get('description', ''), 'speaks': spec.get('voice_asset_id') is not None}
                 for name, spec in cast.items()}
        return task_parameters.prompt(value + '\nCanonical cast and speaking roles: '
                                      + json.dumps(roles, ensure_ascii=False), self.config, screenplay=True)

    def artifact(self, name, function):
        path = self.s.run / 'artifacts' / (name + '.json')
        result = read(path)
        if result is None:
            self.s.status('running', stage=name)
            result = function()
            write(path, result)
            self.s.event('stage_completed', stage=name, artifact=str(path))
        return result

    def advisory(self, name, system, user, **options):
        try:
            return self.models.json(name, system, user, **options)
        except Unavailable as exc:
            self.s.warning(name, exc)
            return {'verdict': 'UNKNOWN', 'issues': [str(exc)], 'advisory_unavailable': True}

    def develop_screenplay(self, direction=''):
        industrial = production_story.enabled(self.config)
        locks=production_story.lock_lines(self.source,self.config['generation_contract']['cast']) if industrial else []
        # A supplied performance with locked dialogue is already past selection.
        manual=(self.config.get('industrial_production') or {}).get('selection')=='manual'
        treatment = production_story.develop(self) if industrial and (not locks or manual) else {}
        writer_rules = prompts.WRITER
        editor_rules = prompts.EDITOR
        validation = {}
        if industrial:
            writer_rules += production_board.SCRIPT_RULES
            editor_rules += ('\nReview the screenplay as a set of dramatic scenes. Check the causal chain, playable action, '
                             'literal dialogue and speaker ownership, and pacing across complete scenes. Use FAIL only '
                             'when the screenplay itself needs changes. Give PASS for a filmable draft that the director '
                             'can break into shots. Give precise fixes if the opening is mostly exposition, '
                             'the next scene would be unchanged without this one, or a revelation has no visible setup. '
                             'Trace the decisive choice back to evidence the character actually perceived. Check that '
                             'a damaged prop or lost resource remains unavailable until plausibly restored. Flag '
                             'repeated actions only when they change neither knowledge nor stakes. Cite the scene '
                             'and smallest workable correction. Put only required screenplay changes in issues or revision_notes.')
            validation = {'validate': lambda doc: production_board.check_script(doc, self.config['generation_contract']['cast'])}
        if self.config.get('director_handoff'):
            from . import narrative
            writer_rules += narrative.WRITING
            editor_rules += narrative.WRITING
            writer_rules += '\nBuild scenes around a choice under pressure and a visible consequence. Allocate time to changes in knowledge, leverage or intent. Spend quiet time on a developing reaction. Never stretch one pause into a sequence to fill duration.'
            editor_rules += '\nTrace each turning point to the action that causes it. Identify repeated holds and missing physical transitions before approving.'
        if self.config.get('director_handoff') and industrial:
            from .director_handoff import opening_deadline
            deadline = opening_deadline(self.source)
            if deadline:
                writer_rules += '\nThe opening event must finish BY the user deadline, measured from frame zero. Keep this original wording intact in scene 1 action: '+deadline['quote']
                previous_check = validation['validate']
                def check_opening(doc):
                    validated = previous_check(doc)
                    if deadline['quote'] not in validated['scenes'][0]['action']:
                        raise ValueError('Retain this exact opening deadline and event in scene 1 action: '+deadline['quote'])
                    return validated
                validation = {'validate':check_opening}
        if locks:
            note="\nThe block 【锁定对白】 is a single ordered ledger of mandatory lines. Copy each one exactly as an individual dialogue entry with its named speaker. The same quote in prose is the same occurrence. Connective lines may be added without changing the facts. Never utter tags."
            writer_rules+=note
            editor_rules+=note
            check_doc=validation['validate']
            validation['validate']=lambda doc:production_story.preserve_lines(check_doc(doc),locks)
        if self.config.get('director_handoff'):
            from . import sound_stage
            writer_rules += sound_stage.WRITER
            editor_rules += sound_stage.WRITER
        from . import short_form, pace_policy
        quick_exchange=industrial and short_form.active(self.source,self.config) and not director_plan.source_scene_timing(self.source)
        if quick_exchange:
            from . import rehearsal
            writer_rules+=pace_policy.WRITER+short_form.WRITE+rehearsal.rehearsal(self.config['target_seconds'])+rehearsal.SCRIPT_NOTE
            editor_rules+=' Issues must contain only mandatory fixes. If issues is nonempty return FAIL. Judge the supplied clock, physical feasibility, calendar and countdown, and whether the ending stalls.'
            editor_rules+=short_form.WRITE+' Review causes and consequences first. Explain any silence or rush flagged by the measured clock.'
        writer = self.screenplay_prompt(writer_rules)
        editor = self.screenplay_prompt(editor_rules) + (review_impact.SCRIPT if industrial else "")
        from . import preparation
        if industrial and preparation.enabled(self.config):
            editor += preparation.SOURCE_FIELDS
        if direction:
            writer += '\nProduction direction from the editor:\n' + direction
            editor += '\nCheck this production direction too:\n' + direction
        memories = self.memory.retrieve('global', {'source': self.source}, 'screenplay/initial')
        draft = self.artifact('screenplay_0', lambda: self.models.json('screenplay/initial', writer,
            {'source': self.source, 'target_seconds': self.config.get('target_seconds', 300),
             'previous_content_experience': memories, **treatment}, max_tokens=20000, **validation))
        def timed(doc):
            return production_board.review_clock(self,doc,direction) if quick_exchange else doc
        for turn in (1, 2):
            clock=short_form.check(timed(draft),self.config['target_seconds']) if quick_exchange else {}
            if quick_exchange:
                clock=rehearsal.full_clock(draft,self.source,self.config['target_seconds'],clock)
            timing_evidence={'reading_clock':clock} if clock else {}
            review = self.artifact(f'editor_{turn}', lambda t=turn, d=draft: self.advisory(f'screenplay/editor_{t}', editor,
                {'source': self.source, 'screenplay': timed(d), **timing_evidence, **treatment}, max_tokens=6000))
            if quick_exchange:
                if turn==2:
                    clock=rehearsal.final_pass(draft,self.source,clock)
                    timing_evidence={'reading_clock':clock}
                review=rehearsal.assess(review,clock)
                if turn==2 and clock.get('required_fixes'):
                    review={**review,'required_fixes':clock['required_fixes']}
            from . import readiness
            if industrial and preparation.enabled(self.config):
                # Validate once, and reserve the source reconciliation path for serious issues.
                self.artifact('screenplay_final_review',lambda:review)
                break
            if (industrial and readiness.enabled(self) and 'validate' in validation and not clock.get('rewrite')
                    and readiness.script(self,draft,review,validation['validate'])!='BLOCK'):
                self.artifact('screenplay_final_review',lambda:review)
                return draft
            if (industrial and review_impact.script_level(review)=='advisory'
                    and not clock.get('rewrite') and not review.get('required_fixes')):
                if review.get('issues') or review.get('verdict')!='PASS':
                    review_impact.gate_script(self,draft,review,validation['validate'])
                self.artifact('screenplay_final_review', lambda: review)
                return draft
            draft = self.artifact(f'screenplay_{turn}', lambda t=turn, d=draft, r=review: self.models.json(
                f'screenplay/rewrite_{t}', writer, {'source': self.source, 'previous': d, 'review': r, **timing_evidence, **treatment}, max_tokens=20000, **validation))
        def final_review(review_name="screenplay/final_review"):
            evidence=short_form.check(timed(draft),self.config['target_seconds']) if quick_exchange else {}
            payload={'source':self.source,'screenplay':timed(draft),**treatment}
            if evidence:
                evidence=rehearsal.full_clock(draft,self.source,self.config['target_seconds'],evidence)
                payload['reading_clock']=evidence
            raw=self.advisory(review_name,editor,payload,max_tokens=6000)
            return rehearsal.assess(raw,evidence) if evidence else raw
        final=self.artifact('screenplay_final_review',final_review)
        from . import readiness
        def recover_source(conflict):
            from .binding_contract import digest
            payload={'source':self.source,'previous':draft,'blocking_review':conflict,
                     'target_seconds':self.config['target_seconds'],**(treatment if manual else {})}
            sig=digest(payload)[:18]
            correction=writer+("\nReconcile the draft with the original user source. Restore missing mandatory "
                 "causes, choices and outcomes. Where needed change the affected scene boundaries or order "
                 "to honor the source. Keep unaffected material, cast, locked dialogue, style and total duration. "
                 "Do not treat examples or inferred preferences from a review as new user requirements.")
            fixed=self.artifact('source_correction_'+sig,lambda:self.models.json(
                'screenplay/source_correction_'+sig,correction,payload,max_tokens=20000,**validation))
            if preparation.enabled(self.config):
                checked=self.artifact('source_recheck_'+sig,lambda:self.advisory(
                    'screenplay/source_recheck_'+sig,preparation.SOURCE_RECHECK,
                    {'source':self.source,'screenplay':fixed,'obligations':conflict},max_tokens=2200))
                return fixed,checked
            validation['validate'](fixed)
            evidence={'source':self.source,'screenplay':timed(fixed),**(treatment if manual else {})}
            if quick_exchange:
                evidence['reading_clock']=rehearsal.full_clock(fixed,self.source,self.config['target_seconds'],
                    short_form.check(timed(fixed),self.config['target_seconds']))
            checked=self.artifact('source_recheck_'+sig,lambda:self.advisory(
                'screenplay/source_recheck_'+sig,editor,evidence,max_tokens=6000))
            return fixed,checked
        from . import preparation
        if industrial and preparation.enabled(self.config):
            return preparation.screenplay(self,draft,final,validation['validate'],recover_source)
        if (industrial and readiness.enabled(self) and 'validate' in validation
                and readiness.script(self,draft,final,validation['validate'])!='BLOCK'):
            return draft
        if industrial and review_impact.script_level(final)=='blocking':
            final={**final,'verdict':'FAIL'}
        if (industrial and final.get('issues') and review_impact.script_level(final)=='advisory'
                and not (final.get('timing_note') or {}).get('rewrite')):
            review_impact.gate_script(self,draft,final,validation['validate'])
            return draft
        if quick_exchange and final.get('verdict')!='PASS':
            if (self.config.get('target_seconds',0)>=60 and '普通话' in self.source
                    and 0<short_form.check(timed(draft),self.config['target_seconds'])['dialogue_fraction']<.50
                    and 'validate' in validation and any(len(x['dialogue'])>=2 for x in draft['scenes'])):
                before=draft
                draft=self.artifact('screenplay_3',lambda:rehearsal.strengthen(self,before,final,validation['validate']))
                if draft!=before:
                    final=self.artifact('screenplay_exit_review',lambda:final_review('screenplay/exit_review'))
            if final.get('verdict')!='PASS' and any('blocking_detail' in s for s in draft['scenes']):
                # No optional additions to blocking can survive a failed review.
                draft=self.artifact('screenplay_4',lambda:rehearsal.drop_optional_blocking(draft))
                final=self.artifact('screenplay_anchor_review',lambda:final_review('screenplay/anchor_review'))
            if (final.get('verdict')!='PASS' and final.get('issues') and self.config.get('studio_sound_design')
                    and 'validate' in validation):
                # A table read can overload a single scene even when the overall fraction is healthy.
                prior=draft
                repair=writer+'\nRepair only the scenes cited in the final review. Keep unchanged scenes, scene order, immutable quotations and their original speakers. First remove redundant additions from overloaded scenes. Show the trigger before the reaction. Do not pad a silent scene. Return the complete screenplay.'
                draft=self.artifact('screenplay_5',lambda:self.models.json('screenplay/conform',repair,
                   {'source':self.source,'previous':prior,'review':final,'target_seconds':self.config['target_seconds'],**treatment},
                   max_tokens=20000,**validation))
                final=self.artifact('screenplay_conform_review',lambda:final_review('screenplay/conform_review'))
                if final.get('verdict')=='FAIL' and locks:
                    final=self.artifact('screenplay_lock_audit',lambda:rehearsal.evidence_review(self,draft,locks,final))
                    if (final.get('verdict')=='FAIL' and final.get('reason') and final.get('issues')
                        and any(k in str(final['issues']) for k in ('转身','看见','看不见','走位','空间','视线','方向','方位'))):
                        prior=draft
                        draft=self.artifact('screenplay_6',lambda:rehearsal.spatial_revision(self,prior,final))
                        validation['validate'](draft)
                        final=self.artifact('screenplay_spatial_audit',lambda:rehearsal.evidence_review(self,draft,locks,final,recheck=True))
        if industrial and self.config.get('studio_sound_design') and (
                review_impact.script_level(final)=='blocking' or final.get('issues')):
            return review_impact.gate_script(self,draft,final,validation['validate'],recover=recover_source)
        return draft

    def plan(self):
        if self.s.data.get('plan'):
            return
        industrial = production_story.enabled(self.config)
        draft = self.develop_screenplay()
        if self.config.get('studio_full_preflight'):
            from .full_precheck import progress
            progress(self,'script')
            write(self.s.run/'artifacts'/'real_media_gate'/'screenplay.json',draft)
        if industrial:
            plan = self.artifact('initial_plan', lambda: director_plan.production_shooting_plan(self, draft))
            initial_duration = duration_budget.director_summary(self.config, plan['clips'])
        else:
            handoff = director_plan.longform_handoff(draft, self.config, self.source)
            director_input = {'host_storyboard_requirements': handoff} if handoff else {}

            def validate(value, *, require_duration=True):
                value = director_plan.validate(value, self.config, source_scene_ids=handoff.get('source_scene_seconds', ()))
                director_plan.validate_longform(value['clips'], self.config, handoff, require_duration=require_duration)
                return value
            bound = binding_contract.enabled(self.config)
            director_blueprint = prompts.BOUND_DIRECTOR if bound else prompts.DIRECTOR
            if handoff:
                director_blueprint += prompts.COMPLETE_LONGFORM_STORYBOARD
            director_prompt = self.prompt(director_blueprint + (drama.STAGING + drama.shot_budget(self.config) if drama.active(self.config) else ''), director_layout=bound)
            plan_tokens = self.config['task_contract'].get('director_max_output_tokens', 24000) if task_parameters.longform(self.config) else 24000
            plan = self.artifact('initial_plan', lambda: self.models.json('director/initial', director_prompt,
                {'source': self.source, 'screenplay': draft, 'target_seconds': self.config.get('target_seconds', 300), **director_input},
                max_tokens=plan_tokens, validate=validate))
            initial_duration = duration_budget.director_summary(self.config, plan['clips'], source_scene_ids=handoff.get('source_scene_seconds', ()))
            timing = {'host_plan_duration': initial_duration} if initial_duration is not None else {}
            review = self.artifact('plan_review', lambda: self.advisory('director/review', self.prompt(prompts.EDITOR),
                {'source': self.source, 'plan': plan, **timing, 'content_issues': content.repeated_events(content.bind_events(plan['clips'])) if content.enabled(self.config) else []}, max_tokens=6000))
            if review.get('verdict') != 'PASS' or (content.enabled(self.config) and content.repeated_events(content.bind_events(plan['clips']))):
                try:
                    revised = self.artifact('plan_revised', lambda: self.models.json('director/rewrite', director_prompt,
                        {'source': self.source, 'previous': plan, 'review': review, **timing, **director_input,
                         **({'screenplay': draft} if handoff else {})}, max_tokens=plan_tokens,
                        validate=lambda value: validate(value, require_duration=False)))
                except Unavailable as exc:
                    self.s.warning('director/rewrite', f'Keeping original executable model plan: {exc}')
                else:
                    revised_duration = duration_budget.director_summary(self.config, revised['clips'], source_scene_ids=handoff.get('source_scene_seconds', ()))
                    if initial_duration and initial_duration['within_hard_bounds'] and not revised_duration['within_hard_bounds']:
                        self.artifact('plan_revision_duration_decision', lambda: {
                            'selected': 'initial_plan', 'rejected': 'plan_revised',
                            'reason': 'The initial plan meets the hard duration contract; the editorial rewrite does not.',
                            'initial_duration': initial_duration, 'revised_duration': revised_duration})
                    else:
                        plan = revised
        if content.enabled(self.config):
            plan['clips'] = content.bind_events(plan['clips'])
        initial_issues = drama.planning_duration_issues(self.config, plan['clips'], duration_budget.issues(self.config,plan['clips']))
        if initial_issues and industrial:
            raise Pending('Shooting plan pacing requires revision: '+str(initial_issues),status='needs_duration_plan')
        if initial_issues:
            def validate_correction(value):
                fixed = validate(value)
                if drama.active(self.config):
                    issues = drama.planning_duration_issues(self.config, fixed['clips'], duration_budget.issues(self.config,fixed['clips']))
                    if issues:
                        raise ValueError(str(issues) + ' ' + drama.shot_budget(self.config))
                return fixed
            plan = self.artifact('plan_duration_correction', lambda: self.models.json('director/duration_correction', director_prompt,
                {'source': self.source, 'previous': plan, 'budget_issues': initial_issues,
                 'instruction': task_parameters.duration_correction(self.config), **director_input,
                 **({'screenplay': draft} if handoff else {})}, max_tokens=plan_tokens, validate=validate_correction))
            if content.enabled(self.config):plan['clips']=content.bind_events(plan['clips'])
        plan = character_stages.prepare_plan(plan, self.config)
        binding_contract.validate_source(plan, self.config)
        duration_budget.admit(self.config,plan['clips'])
        if industrial and self.config.get('director_handoff'):
            from .full_precheck import confirm
            from . import short_form
            confirm(draft,plan['clips'])
            # Save shared evidence even when the optional all-asset gate is off.
            pacing=short_form.active(self.source,self.config)
            write(self.s.run/'artifacts'/'studio_planning.json',dict(
                dialogue_pacing=pacing,script_clock=short_form.check(draft,self.config['target_seconds']) if pacing else {},
                coverage_risks=short_form.risk(plan['clips'],opening=pacing),
                spoken_lines=sum(len(c.get('dialogue') or []) for c in plan['clips']),
                clips=len(plan['clips'])))
        if initial_duration is not None:
            self.s.check_stop()
        character_stages.freeze_plan(self.s, plan, self.config)
        self.s.data['plan'] = plan
        self.s.data['plan_revision'] = 1
        for index, asset in enumerate(plan['assets']):
            if not isinstance(asset, dict):
                continue
            ident = str(asset.get('id') or f'asset_{index + 1:03d}')
            self.registry.declare(ident, asset)
        self.s.save()
        self.s.event('plan_published', clips=len(plan['clips']), assets=len(self.s.data['assets']),
                     planned_seconds=sum(c['seconds'] for c in plan['clips']))

    def catalog(self):
        return shot_policy.visible_catalog(character_stages.annotate_catalog(self.registry.catalog(), self.s.data.get('assets', {}), self.s.data.get('plan', {}), self.config), self.config)

    def asset_updates(self, updates, operation=None):
        if completion_flow.enabled(self.config):
            from . import completion_memory, completion_assets
            if completion_memory.enabled(self.config):
                return completion_assets.apply(self, updates, operation)
            return completion_flow.defer_assets(self, updates, operation)
        if self.config.get('selective_repair') and updates:
            raise Pending('Selective repair preserves existing character and voice assets; unsupported new asset proposal', status='needs_binding_clarification')
        if content.closed_loop_enabled(self.config):
            return asset_actions.apply(self, updates, operation or 'asset_intents/'+key(updates))
        for index, raw in enumerate(updates if isinstance(updates, list) else []):
            if not isinstance(raw, dict) or not any(raw.get(k) for k in ('prompt', 'description', 'path')):
                continue
            ident = str(raw.get('id') or f'new_asset_{len(self.s.data["assets"]) + index + 1}')
            self.registry.declare(ident, raw)

    def ensure_assets(self, only_ids=None, *, optional=False, admit_required=True):
        def remember(stage, operation, outcome, details):
            if optional:
                from .completion_memory import export
                return export(self,operation,outcome,details,stage=stage)
            return self.memory.record(stage,operation,outcome,details)
        from . import voice_audition
        # VoiceDesign/imports precede voice clones even if the director listed them later.
        pending = sorted(list(self.s.data['assets'].items()), key=lambda pair: generator(pair[1]['spec']) == 'voice_clone')
        if voice_audition.enabled(self.config):
            wanted = only_ids
            if wanted is None and completion_flow.enabled(self.config):
                wanted = completion_flow.required_ids(self)
            only_ids = voice_audition.dependencies(wanted, self.s.data['assets'], self.config)
            pending.sort(key=lambda pair: {'voice_design': 1, 'voice_clone': 2}.get(generator(pair[1]['spec']), 0))
        for ident, row in pending:
            if only_ids is not None and ident not in only_ids:
                continue
            if only_ids is None and completion_flow.enabled(self.config) and ident not in completion_flow.required_ids(self):
                continue
            prompt = row.get('pending_prompt')
            if not prompt:
                from .retained_portrait import reconcile
                reconcile(self,ident,row)
                continue
            if voice_audition.applies(row['spec'], self.config):
                row['voice_design_backend'] = voice_audition.BACKEND
            managed = asset_fallback.applies(self,row,optional) and asset_lifecycle.enabled(self.config)
            takes=(1,2)
            if asset_lifecycle.enabled(self.config):
                from . import calibration_recovery, asset_permissions
                if calibration_recovery.adopt(self,ident,row):continue
                from .explicit_recovery import adopt_retained_voice
                if adopt_retained_voice(self,ident,row):continue
                from . import portrait_scope
                if not optional and not managed and asset_lifecycle.resume_minor(self,ident,row):continue
                if not optional and not managed and portrait_scope.reconcile(self,ident,row):continue
                if (not optional and row.get('dependency_state')=='blocked'
                        and asset_lifecycle.recover_timbre(self,ident,row,row.get('pending_version'))):continue
                if asset_lifecycle.reconcile_blocked_voice_observation(self,ident,row):continue
                if asset_permissions.generation_blocked(self,ident,row):
                    if not optional:
                        raise Pending('Reuse-only voice permission forbids new generation',status='asset_generation_forbidden')
                    row.update(dependency_state='optional_unavailable',pending_prompt=None,
                               last_generation_failure='Reuse-only authorization forbids descendant generation')
                    self.registry.save()
                    self.s.event('retained_voice_generation_blocked',asset_id=ident,new_generation=False)
                    continue
                takes=asset_lifecycle.candidate_takes(self,ident,row,managed=managed)
            if shot_policy.no_score(self.config) and shot_policy.is_music(row['spec']):
                self.s.event('asset_omitted_by_music_policy', asset_id=ident, generator=generator(row['spec']),
                             reason='Explicit no-score policy; raw asset proposal retained, no GPU attempt submitted')
                row['pending_prompt'] = None
                self.registry.save()
                continue
            signature = parameter_signature({**row['spec'], 'generator': generator(row['spec'])})
            if row.get('parameter_failure', {}).get('signature') == signature:
                row['pending_prompt'] = None
                self.registry.save()
                continue
            version = row.get('pending_version') or row.get('generation', 0) + 1
            row['pending_version'] = version
            self.registry.save()
            history_key = f'asset/{ident}/version_{version}'
            spec = row['spec'];mode = generator(spec)
            reference = next((a for a in self.catalog() if a['id'] == spec.get('reference_asset_id')), None)
            if voice_audition.applies(spec, self.config):
                portrait_id = voice_audition.portrait_id(spec, self.config)
                reference = next((a for a in self.catalog() if a['id'] == portrait_id and a['kind'] == 'image'), None)
                if reference is None:
                    if optional:
                        self.s.event('optional_voice_waits_for_portrait', asset_id=ident, portrait_id=portrait_id)
                        continue
                    raise Pending('Voice audition needs the selected portrait for ' + str(portrait_id), status='needs_asset_repair')
            experience = self.memory.retrieve('asset', spec, history_key)
            if experience and not optional:
                prepared = self.artifact(history_key.replace('/', '_') + '_prepare', lambda: self.advisory(
                    history_key + '/prepare', prompts.ASSET,
                    {'asset': spec, 'previous_prompt': prompt, 'content_experience': experience,
                     'actual_asset_catalog': self.catalog()}))
                if isinstance(prepared.get('prompt'), str) and prepared['prompt'].strip():
                    prompt = prepared['prompt']
                proposed = next((a for a in self.catalog() if a['id'] == prepared.get('reference_asset_id')
                                 and a.get('track_type') in ('synthetic_voice', 'isolated_voice')), None)
                if mode == 'voice_clone' and proposed:
                    reference = proposed
            stage_parent = character_stages.generation_parent(self, ident)
            parents, successful = ([stage_parent] if stage_parent else row['versions'][-1:]), []
            age_edit = (character_stages.age_edit_mode(spec) if stage_parent and mode == 'qwen_image'
                        and self.config.get('image_provider', {}).get('model') == 'Qwen-Image-2.1' else None)
            published_minor=False
            if managed:
                ledger = row.get('lifecycle_attempts',{})
                retained = [ledger[f'{version}/{n}'] for n in takes if f'{version}/{n}' in ledger]
                successful = [r['actual'] for r in retained if r.get('actual')]
                if asset_fallback.best(self,row,successful):
                    takes = ()
                else:
                    takes = tuple(n for n in takes if f'{version}/{n}' not in ledger)
                if retained and takes:
                    prompt = row.get('retry_prompts',{}).get(f'{version}/{takes[0]}',prompt)
                    parents = [stage_parent] if stage_parent else []
            for take in takes:
                if self.config.get('audition_revision_policy')=='bound_voice' and voice_audition.applies(spec,self.config):
                    prompt=row.get('retry_prompts',{}).get(f'{version}/{take}',prompt)
                name = f'{version}_{take}_{__import__("hashlib").sha256(ident.encode()).hexdigest()[:12]}'
                self.s.status('running', stage='asset.generate', asset=ident, version=version, generator=mode)
                try:
                    from .asset_permissions import assert_generation_allowed
                    assert_generation_allowed(self.config,self.s,{**spec,'id':ident},reference)
                    character_stages.assert_generation_allowed(self, ident, spec)
                    generation_prompt = prompt
                    if (mode=='qwen_image' and spec.get('character_stage') and spec.get('stage_rank')==0
                            and self.config.get('readiness_policy')=='execution' and spec.get('canonical_image_asset_id')==ident):
                        generation_prompt=film_style.portrait_prompt(spec,prompt,film_style.for_agent(self),retry=take>1)
                    elif mode == 'qwen_image' and spec.get('character_stage'):
                        generation_prompt += '\nHOST-OWNED CHARACTER STAGE (takes priority over incompatible optional repair prose): ' + spec['description'] + '. Preserve this same person identity; do not revert to another life stage.'
                    if mode == 'qwen_image':
                        if age_edit:
                            generation_prompt = character_stages.age_edit_prompt(spec['description'], age_edit, prompt)
                        if managed:
                            generation_prompt = asset_fallback.retry_prompt(spec,generation_prompt,take,
                                asset_fallback.budget(self.config),closeup=spec.get('stage_rank')==0
                                and spec.get('role')=='character' and not asset_fallback.locked(self,ident))
                        generation_prompt = film_style.image_request_prompt(self, name, generation_prompt)
                        asset = self.media.image(name, generation_prompt, parents=parents, seed=42 + version * 10 + take,
                                                 **({'age_edit': age_edit} if age_edit else {}))
                    elif mode == 'import':
                        asset = self.media.import_asset(name, spec)
                    else:
                        audio_spec = {**spec, 'prompt': prompt}
                        if voice_audition.applies(spec, self.config):
                            prior = row.get('lifecycle_attempts', {}).get(f'{version}/{take - 1}', {})
                            bound=self.config.get('audition_revision_policy')=='bound_voice'
                            audio_spec['_audition_retry_conditions'] = voice_audition.retry_conditions(prior,bound=bound)
                            if bound:
                                audio_spec['_prior_audition_sha']=((prior.get('actual') or {}).get('provenance') or {}).get('audition_prompt_sha256')
                        asset = self.media.audio(name, audio_spec, reference, seed=42 + version * 10 + take)
                except AudioParameterError as exc:
                    if asset_lifecycle.enabled(self.config):asset_lifecycle.record_attempt(row,version,take,failure=exc)
                    row['parameter_failure'] = {'signature': signature, 'reason': str(exc)}
                    row['last_generation_failure'] = str(exc)
                    self.s.warning(history_key, exc)
                    remember('asset', history_key + f'/take_{take}/parameter_failure', 'technical_failure',
                                       {'asset': spec, 'reason': str(exc), 'generator': mode,
                                        'retry_requires_parameter_change': True})
                    break
                except Unavailable as exc:
                    if asset_lifecycle.enabled(self.config):asset_lifecycle.record_attempt(row,version,take,failure=exc)
                    row['last_generation_failure'] = str(exc)
                    self.s.warning(history_key, exc)
                    remember('asset', history_key + f'/take_{take}/failure', 'technical_failure',
                                       {'asset': spec, 'reason': str(exc), 'generator': mode})
                    if managed:
                        self.s.save()
                    if isinstance(exc,RuntimeUnavailable):
                        self.registry.save()
                        raise Pending('Local runtime failure retained; repair the runtime before another asset candidate: '+str(exc),status='needs_runtime_repair') from exc
                    continue
                kind = asset['kind']
                reviewer = 'doubao' if self.feedback_enabled and kind in ('image', 'video') else 'gemini'
                asset_media = [{'path': asset['path'], 'label': 'Actual reference asset'}]
                if (optional or stage_parent) and kind == 'image' and parents:
                    from pathlib import Path
                    asset_media += [{'path':p['path'],'label':'Retained parent reference; preserve character identity if present'}
                        for p in parents[:1] if Path(p.get('path','')).is_file()]
                if self.feedback_enabled and kind == 'video':
                    frames = visual_frames(self.config, self.s.run, asset, 'asset_' + name)
                    asset_media = [{'path': f['path'], 'label': f"Silent reference video frame {f['time_s']:.3f}s"}
                                   for f in frames['frames']]
                asset_prompt = prompts.ASSET_FEEDBACK if self.feedback_enabled else (
                    prompts.IMAGE_REVIEW if kind == 'image' else prompts.AUDIO_REVIEW if kind == 'audio' else prompts.REFERENCE_VIDEO_REVIEW)
                if self.feedback_enabled and kind == 'image':
                    asset_prompt += ('\nFor a still image, list concrete visible details in observed_events even '
                                     'if there are no defects or temporal events. If using visible_evidence instead, '
                                     'return a list of concrete details actually visible in the submitted image.')
                if kind == 'image' and not optional and not stage_parent and self.feedback_enabled:
                    from . import portrait_scope
                    if portrait_scope.eligible(spec,self.config):
                        asset_prompt += portrait_scope.GUIDE
                if stage_parent:
                    asset_prompt += '\nCompare the actual generated character image with the supplied canonical parent. Report same-person facial identity and requested life-stage/wardrobe separately with concrete visible evidence. Provenance alone is not visual identity or age acceptance.'
                if age_edit:
                    asset_prompt += character_stages.AGE_REVIEW_GUIDE
                review_target=asset_lifecycle.review_target(spec,self.config)
                style = film_style.for_agent(self) if kind == 'image' else None
                if style:
                    asset_prompt += film_style.IMAGE_REVIEW_GUIDE
                    review_target = {**review_target, 'film_visual_style': style}
                if review_target.get('calibration_policy')==asset_lifecycle.CALIBRATION:
                    asset_prompt+=asset_lifecycle.CALIBRATION_REVIEW_GUIDE
                if voice_audition.is_audition(asset):
                    asset_prompt += voice_audition.REVIEW_GUIDE
                    if self.config.get('audition_revision_policy')=='bound_voice':
                        asset_prompt += voice_audition.CALIBRATION_GUIDE
                # Keep a completed audition when the remote listening service is unavailable.
                review_call = voice_audition.reviewer(self) if voice_audition.is_audition(asset) else self.advisory
                if not optional and self.feedback_enabled and asset_lifecycle.enabled(self.config) and (
                        voice_audition.is_audition(asset) or (kind=='image' and not stage_parent and spec.get('role')=='character')):
                    asset_prompt += asset_lifecycle.REFERENCE_GUIDE
                support=kind=='image' and not optional and spec.get('role') in ('prop','scene') and self.config.get('readiness_policy')=='execution' and self.feedback_enabled
                if support:
                    asset_prompt+=review_impact.SUPPORT_REVIEW
                    review_target={**review_target,'user_source':self.source}
                canonical=kind=='image' and not stage_parent and spec.get('role')=='character' and not optional
                staged=bool(stage_parent and not optional and self.feedback_enabled and kind=='image'
                            and self.config.get('readiness_policy')=='execution' and spec.get('role')=='character')
                if staged:
                    asset_prompt+=review_impact.STAGED_PORTRAIT
                    review_target={**review_target,'user_source':self.source}
                if canonical:
                    asset_prompt+=review_impact.PORTRAIT
                    if managed and not asset_fallback.locked(self,ident):
                        asset_prompt+=asset_fallback.GUIDE
                    review_target={**review_target,'user_source':self.source}
                from . import technical
                if not optional and self.config.get('reference_review_scope')=='technical':
                    asset_prompt+=technical.GUIDE
                review = self.artifact(f'asset_review_{name}', lambda: review_call(
                    history_key + f'/review_{take}', asset_prompt,
                    {'requested_asset': review_target, 'generation_is_only_a_target': prompt, 'modality': kind,
                     **({'sound_purity_required':'Report speech_present and human_vocalization as booleans, background_music and actual observations. No human voices allowed.'} if optional and spec.get('role') in ('music','ambience') else {})},
                    provider=reviewer, media=asset_media, max_tokens=3500))
                review=asset_lifecycle.clarify_voice_review(self,'asset_review_'+name,spec,asset,review,asset_media)
                if kind == 'image':
                    review = asset_lifecycle.normalize_static_image_review(review)
                if voice_audition.is_audition(asset) and voice_audition.clean_single_speaker(review):
                    asset = {**asset, 'track_type': 'isolated_voice'}
                if mode == 'import' and kind == 'audio' and spec.get('role') == 'voice' and review.get('content_type') == 'single_speaker_voice' and review.get('background_music') is False:
                    asset['track_type'] = 'isolated_voice'
                actual = {**asset, 'generator': mode, 'review': review, 'prompt': generation_prompt, 'version': version,
                          'effective_reference_asset_id': (reference or {}).get('id')}
                actual = character_stages.stamp_generated(self, ident, actual, stage_parent)
                successful.append(actual)
                remember('asset', history_key + f'/take_{take}', 'observed_asset_review',
                    {'asset_spec': spec, 'receipt': asset, 'review': review, 'previous_versions': parents,
                     'retrieved_memory_ids': [m['id'] for m in experience]})
                score = review.get('score')
                asset_ok = (review.get('decision') == 'accept' and bool(review.get('reason'))
                            and (bool(review.get('observed_events')) or (kind == 'image' and asset_lifecycle.static_image_evidence(review)))) if self.feedback_enabled else (
                            review.get('verdict') == 'PASS' and isinstance(score, (int, float)) and score >= 4)
                from . import readiness
                if self.feedback_enabled and readiness.audition(self,actual,review,spec):
                    asset_ok = True
                if asset_lifecycle.enabled(self.config) and spec.get('role')=='voice':asset_ok=asset_ok and asset_lifecycle.voice_report_usable(actual,review)
                if optional and spec.get('role') in ('music','ambience'):
                    asset_ok = asset_ok and review.get('speech_present') is False and review.get('human_vocalization') is False
                    if spec['role']=='ambience':asset_ok=asset_ok and review.get('background_music') is False
                if voice_audition.is_audition(actual):
                    asset_ok = asset_ok and voice_audition.clean_single_speaker(review)
                    if self.config.get('audition_revision_policy')=='bound_voice':
                        asset_ok = bool(asset_ok and not review.get('intrusive_noise')
                            and not review.get('blockers') and review.get('clean_audio') is not False
                            and review.get('speaker_identity_ok') is not False)
                if age_edit:
                    actual['character_age_defects'] = character_stages.age_review_defects(review)
                    asset_ok = asset_ok and not actual['character_age_defects']
                if style and film_style.medium_conflicts(style, review.get('observed_medium')):
                    actual['visual_style_conflict'] = {'expected': style['medium'],
                                                       'observed': review['observed_medium']}
                    asset_ok = False
                if (canonical or staged or support) and review_impact.disqualified(actual):asset_ok=False
                if support and not review_impact.support_observed(actual):asset_ok=False
                if staged and 'stage_use' in review and not review_impact.stage_ok(review):asset_ok=False
                if not asset_ok and not optional and self.config.get('reference_review_scope')=='technical':
                    scoped=technical.scope(self,ident,spec,actual)
                    if scoped is not actual:
                        actual.update(scoped)
                        review=actual['review']
                        self.s.event('reference_scope_warning',asset_id=ident,original_decision=actual['unscoped_review']['decision'],media_sha256=actual['sha256'])
                if canonical and not asset_ok and asset_lifecycle.enabled(self.config):
                    if not managed or not asset_fallback.identity_proof({**actual,'feedback_accepted':False},spec):
                        actual['review']=review_impact.clarify_identity(self,ident,spec,actual)
                actual['feedback_accepted'] = asset_ok
                if asset_lifecycle.enabled(self.config):
                    if readiness.enabled(self) and kind=='image' and mode=='qwen_image':
                        readiness.image_attempt(self,ident,row,version,take,actual,parents)
                    asset_lifecycle.record_attempt(row,version,take,actual=actual)
                if managed:
                    self.s.save()
                    if asset_fallback.eligible(self,row,actual):
                        break
                elif asset_ok:
                    break
                from . import preparation
                if (not managed and not optional and preparation.enabled(self.config) and
                        preparation.support_warning(self,ident,spec,actual)):
                    preparation.record(self,'asset',ident,'WARN','verified_support',action='retain_best')
                    break
                if (not managed and not optional and self.feedback_enabled and asset_lifecycle.enabled(self.config)
                        and ident in asset_lifecycle.required_ids(self)
                        and asset_lifecycle.use_minor(self,ident,row,[actual],version)):
                    # Published with its evidence already. Do not run finish_asset again.
                    published_minor=True
                    break
                if take < max(takes) and mode != 'import':
                    change = self.advisory(readiness.revision_key(self,history_key,take), prompts.ASSET,
                        {'asset': spec, 'review': review, 'previous_prompt': prompt, 'content_experience': experience,
                         'actual_asset_catalog': self.catalog()})
                    proposed_prompt = change.get('prompt')
                    if isinstance(proposed_prompt,str) and proposed_prompt.strip():
                        prompt = proposed_prompt
                    if managed or (voice_audition.applies(spec,self.config) and self.config.get('audition_revision_policy')=='bound_voice'):
                        row.setdefault('retry_prompts',{})[f'{version}/{take+1}'] = prompt
                        self.s.save()
                    if mode == 'voice_clone' and not optional:
                        proposed = next((a for a in self.catalog() if a['id'] == change.get('reference_asset_id')
                                         and a.get('track_type') in ('synthetic_voice', 'isolated_voice')), None)
                        if proposed:
                            reference = proposed
                    if kind == 'image':
                        parents = ([stage_parent] if age_edit else
                                   [stage_parent, asset] if stage_parent else [asset])
                        if managed:
                            parents = [stage_parent] if stage_parent else []
                            self.s.event('discard_rejected_parent',asset_id=ident,take=take)
                        elif canonical and version==1 and review_impact.disqualified(actual):
                            parents=[]
                            self.s.event('discard_rejected_parent',asset_id=ident,take=take)
            if asset_lifecycle.enabled(self.config):
                if not published_minor:
                    asset_lifecycle.finish_asset(self,ident,row,successful,version,optional=optional)
                continue
            successful = [v for v in successful if not v.get('character_age_defects')
                          and (not voice_audition.is_audition(v) or v.get('feedback_accepted'))]
            if successful:
                best = (next((v for v in reversed(successful) if v.get('feedback_accepted')), successful[-1])
                        if self.feedback_enabled else max(successful, key=lambda v: v['review'].get('score') if isinstance(v['review'].get('score'), (int, float)) else -1))
                self.registry.publish(ident, best)
                row.pop('parameter_failure', None)
                row.pop('last_generation_failure', None)
            else:
                self.s.warning(history_key, 'No new usable asset; retaining previous references without inventing media')
            row['pending_prompt'] = None;row['generation'] = version;row['pending_version'] = None
            self.registry.save()

        if not optional and admit_required:asset_lifecycle.admit_assets(self)
        if content.closed_loop_enabled(self.config):
            asset_actions.settle(self)

    def references(self, ids, plan=None):
        plan = plan or {}
        catalog = self.catalog()
        if isinstance(ids,list):
            ids = asset_fallback.selection(self,ids,catalog)
        wanted = set(str(i) for i in ids) if isinstance(ids, list) else set()
        windows = plan.get('reference_windows')
        windows = {str(w.get('id')): w for w in windows if isinstance(w, dict)} if isinstance(windows, list) else {}
        counts = {kind: sum(a['kind'] == kind and a['id'] in wanted for a in catalog) for kind in ('audio', 'video')}
        prepared = []
        for asset in catalog:
            if asset['id'] in wanted and asset['kind'] in counts and hasattr(self.media, 'reference_excerpt'):
                window = windows.get(asset['id'], {})
                share = 15 / max(1, min(3, counts[asset['kind']]))
                try:
                    asset = self.media.reference_excerpt(asset, duration=window.get('seconds', share), start=window.get('start_s', 0))
                except Unavailable as exc:
                    self.s.warning('reference_window/' + asset['id'], exc)
                    continue
            prepared.append(asset)
        anchors = {} if shot_policy.enabled(self.config) else {
            'first_frame_id': plan.get('first_frame_id'), 'last_frame_id': plan.get('last_frame_id')}
        result = voice_lineage.annotate(select_references(prepared, ids, **anchors), catalog, self.s.data, self.config)
        from . import completion_memory, completion_assets
        return completion_assets.annotate_sounds(self,result) if completion_memory.enabled(self.config) else result

    def ensure_voice_observation(self, candidate):
        review, clip = candidate['review'], candidate.get('source_clip', candidate.get('clip', {}))
        scores = review_scores(review)
        if not isinstance(review, dict) or 'speaker_consistency' not in scores:
            return
        if (clip.get('dialogue') or isinstance(review.get('voice_observation'), dict)
                or candidate.get('voice_observation') is not None
                or scores.get('speaker_consistency') is not None):
            return
        # Empty transcript is not proof of absence. Old reviews lacking an
        # explicit observation get one separate real-audio observation, once.
        cid, take = clip['id'], candidate['take']
        observation = self.artifact(f'voice_observation_{cid}_{take}', lambda: self.advisory(
            f'voice_observation/{cid}/{take}', prompts.VOICE_OBSERVATION,
            {'task': 'Observe the complete actual native audio track; do not rescore the candidate.'},
            provider='gemini', media=[{'path': candidate['receipt']['audio_path'], 'label': 'Complete actual native soundtrack'}],
            max_tokens=1500))
        candidate['voice_observation'] = observation
        self.s.save()

    def refresh_quality(self):
        for candidates in self.s.data['candidates'].values():
            for candidate in candidates:
                if not candidate.get('review') or not candidate.get('receipt'):
                    continue
                self.ensure_voice_observation(candidate)
                self._update_quality(candidate)
        for selected in self.s.data['selected']:
            cid = selected['clip']['id']
            candidate = next((c for c in self.s.data['candidates'].get(cid, [])
                              if c['take'] == selected['take'] and c.get('receipt', {}).get('sha256') == selected['receipt']['sha256']), None)
            if candidate and candidate.get('voice_observation') is not None:
                selected['voice_observation'] = deepcopy(candidate['voice_observation'])
            self._update_quality(selected)
        self.s.save()

    def repair_retained_decisions(self):
        """Explicit engineering receipt: exact selected review, no media regeneration."""
        if not decision_contract.enabled(self.config):
            return
        for task in self.config.get('review_system', {}).get('retained_decision_repairs', []):
            self.s.check_stop()
            operation = 'decision_contract/' + decision_contract.digest(task)
            receipts = self.s.data.setdefault('decision_repair_receipts', {})
            if operation in receipts:
                continue
            cid, take = task['clip_id'], task['take']
            candidate = next(c for c in self.s.data['candidates'][cid] if c['take'] == take)
            if (candidate['receipt']['sha256'] != task['media_sha256']
                    or decision_contract.digest(candidate['review']) != task['review_sha256']):
                from .storage import Pending
                raise Pending('Retained review repair differs from its exact authorized snapshot')
            before = deepcopy(candidate['review'])
            repaired = decision_contract.reconcile(self, cid, candidate, before)
            history = {'operation': operation, 'before': before, 'before_sha256': task['review_sha256'],
                       'after_sha256': decision_contract.digest(repaired), 'media_unchanged': True,
                       'framework_release': self.config.get('framework_release')}
            candidate.setdefault('review_history', []).append(history)
            candidate['review'] = repaired
            self._update_quality(candidate)
            for selected in self.s.data['selected']:
                if selected['clip']['id'] == cid and selected['take'] == take and selected['receipt']['sha256'] == task['media_sha256']:
                    selected.setdefault('review_history', []).append(deepcopy(history))
                    selected['review'] = deepcopy(repaired)
                    self._update_quality(selected)
                    selected.setdefault('selection_record', {}).update(candidate_decision=repaired['feedback_decision']['decision'],
                        remaining_issues=selected['quality']['unresolved_findings'],
                        decision_repair_operation=operation)
            receipts[operation] = {k: v for k, v in history.items() if k != 'before'}
            self.s.save()
            self.s.event('retained_decision_repaired', clip_id=cid, take=take, receipt=receipts[operation],
                         quality=candidate['quality'], original_model_artifacts_unchanged=True)
            self.memory.record('shared', operation, 'engineering_report_correction',
                {'lesson': '修复报告字段冲突不等于修复媒体。当前已消除的问题不用fix_local；呼吸等非言语不要求对白清晰度。实际口型、声源绑定和真实缺陷仍须原观察证据。',
                 'receipt': receipts[operation], 'quality': candidate['quality'], 'new_media_generated': False,
                 'media_improvement_claim': 'none; same original bytes and observations'})

    def _update_quality(self, candidate):
        value = candidate_quality(candidate)
        if candidate.get('quality') != value:
            before = deepcopy(candidate.get('quality'))
            candidate.setdefault('quality_history', []).append({'time': time.time(), 'before': before,
                'after': deepcopy(value),
                'reason': 'derived_quality_recomputed' if content.closed_loop_enabled(self.config) else 'voice_dimension_applicability',
                'framework_release':self.config.get('framework_release'),
                'original_review_unchanged':True})
            candidate['quality'] = value
            clip = candidate.get('source_clip', candidate.get('clip', {}))
            self.s.event('quality_applicability_updated', clip_id=clip.get('id'), take=candidate['take'],
                         before=before, after=value, original_review_unchanged=True)

    def resolve_character_anchors(self,clip):
        """Apply the same cast-family mapping as planned_reference_ids before capture."""
        if not clip.get('continuity_refs') or not character_stages.enabled(self.config):
            return clip
        bindings=clip.get('character_stage_bindings') or {}
        if not bindings:return clip
        opts=self.config.get('industrial_production') or {}
        protected=set(opts.get('locked_asset_states',()))|set(opts.get('locked_asset_views',()))
        rules,excluded,_=production_assets.requirements(clip)
        protected.update(rules)
        protected.update(excluded)
        library=self.s.data['plan'].get('character_reference_stages',{})
        mapping={}
        for role,b in bindings.items():
            if role not in clip.get('visible_roles',[]):continue
            stages=library.get(role,{}).get('stages',[])
            target=b['image_asset_id']
            if not any(s['id']==b['stage'] and s['image_asset_id']==target for s in stages):continue
            for stage in stages:
                old=stage['image_asset_id']
                if old not in clip['continuity_refs'] or old in protected or old==target:continue
                spec=self.s.data['assets'].get(old,{}).get('spec',{})
                if (spec.get('kind')=='image' and spec.get('role')=='character'
                        and spec.get('character_role')==role and spec.get('canonical_image_asset_id')==b['canonical_image_asset_id']):
                    mapping[old]=target
        if not mapping:return clip
        self.s.event('character_continuity_resolved',clip_id=clip['id'],mapping=mapping)
        return {**clip,'continuity_refs':list(dict.fromkeys(mapping.get(k,k) for k in clip['continuity_refs']))}

    def capture_references(self,references,clip,plan,image_fallbacks):
        clip=self.resolve_character_anchors(clip)
        capture_clip=clip
        references = drama.shot_views(self, references, clip, plan)
        references = production_assets.bind_assets(
            self, references, clip, plan, fallbacks=image_fallbacks if binding_contract.enabled(self.config) else None)
        references = drama.turnaround_references(self, references, clip)
        if production_camera.enabled(self.config):
            capture_clip, references = production_camera.prepare_take(self, references, clip, plan)
        return capture_clip,references

    def render_clip(self, clip):
        if completion_flow.enabled(self.config):
            clip = production_restage.resolve(self, completion_flow.execution_clip(self, clip))
        if self.config.get("shooting_director"):
            from . import shooting_director
            clip = shooting_director.direct(self, clip)
        self._completion_clip = clip
        asset_lifecycle.admit_assets(self)
        cid = clip['id']
        candidates = self.s.data['candidates'].setdefault(cid, [])
        from . import dialogue_integrity
        if dialogue_integrity.enabled(self.config):
            for item in candidates:
                if item.get('review'):
                    item['dialogue_integrity_audit'] = dialogue_integrity.audit_candidate(item)
            self.s.save()
        window_start = attempt_budget.start(self.s, cid)
        for take in attempt_budget.slots(self.s, self.config, cid):
            self.s.check_stop()
            existing = next((c for c in candidates if c['take'] == take), None)
            if existing and (existing.get('review') or existing.get('technical_failure')):
                if existing.get('review'):
                    self.learn_local(cid,candidates,existing)
                if existing.get('review') and candidate_quality(existing)['ok']:
                    break
                continue
            if take > attempt_budget.limit(self.config) and window_start == 1:
                folder = self.s.run/'media/videos'/f'{cid}_take_{take}'
                if not existing or not existing.get('receipt') and not (folder/'submitted.json').exists():
                    self.s.event('video_budget_prevents_unsubmitted_candidate', clip_id=cid, take=take)
                    continue
            if existing is not None and completion_flow.enabled(self.config):
                completion_flow.reconcile_prepared_direction(self, clip, existing)
            self.s.status('running', stage='clip.local_plan', clip_id=cid, take=take)
            plan_name = f'local_{cid}_{take}'
            def propose():
                return self.advisory(plan_name, self.prompt((prompts.LOCAL_EVIDENCE + (prompts.LOCAL_CLOSED_LOOP if content.closed_loop_enabled(self.config) else '')) if content.enabled(self.config) else prompts.LOCAL + (prompts.FEEDBACK_LOCAL if self.feedback_enabled else '')), {
                    'clip': clip, 'actual_asset_catalog': self.catalog(),
                    'runtime_capabilities':attempt_budget.capabilities(self.s,cid,take) if content.closed_loop_enabled(self.config) else None,
                    'editing_policy': shot_policy.context(self.config),
                    'unavailable_assets': self.registry.unavailable(), 'h3_guide': self.guide,
                    'selected_prefix_observations': (content.prefix_facts(self.s.data['selected'][-3:]) if content.enabled(self.config) else [{'clip': s['clip'], 'review': s['review']} for s in self.s.data['selected'][-3:]]),
                    'speech_budget': content.speech_budget(clip, self.catalog()) if content.enabled(self.config) else None,
                    'actual_candidates': (evidence_policy.memory_view if evidence_policy.enabled(self.config) else lambda x:x)([{**{k: c[k] for k in ('take', 'plan', 'review', 'technical_failure') if k in c}, **({'quality':candidate_quality(c)} if c.get('review') else {}), **({'actual_media_facts':evidence_policy.media_facts(c)} if evidence_policy.enabled(self.config) and c.get('receipt') else {})} for c in candidates]),
                    'content_experience': self.memory.retrieve('local', {'clip': clip, 'reviews': [c.get('review') for c in candidates]}, plan_name)}, max_tokens=10000)
            if (task_parameters.longform(self.config) and existing is not None
                    and completion_flow.enabled(self.config) and isinstance(existing.get('plan'), dict)):
                # The saved plan already binds the caption and H3 request. In
                # particular, retain its admitted length after an interruption.
                plan = deepcopy(existing['plan'])
            else:
                plan = (completion_flow.generation_plan(self, clip, take, plan_name, candidates)
                        if completion_flow.enabled(self.config) else self.artifact(plan_name, propose))
            if completion_flow.enabled(self.config):
                plan = completion_flow.stop_plan(plan, candidates)
            if not completion_flow.enabled(self.config) and content.closed_loop_enabled(self.config) and plan.get('decision')=='select_best' and plan.get('stop_reason') not in ('accepted','no_useful_local_change','attempts_exhausted'):
                plan = self.artifact(plan_name+'_stop_reconciliation',lambda: self.advisory(
                    plan_name+'/stop_reconciliation',self.prompt(prompts.LOCAL_EVIDENCE+prompts.LOCAL_CLOSED_LOOP),
                    {'clip':clip,'original_stop_proposal':plan,'runtime_capabilities':attempt_budget.capabilities(self.s,cid,take),
                     'actual_candidates':[{'take':c['take'],'quality':candidate_quality(c),'review':c['review']} for c in candidates if c.get('review')],
                     'instruction':'Clarify stop reason against retained candidates; no assumption that a new take prevents rollback.'},max_tokens=10000))
            if not completion_flow.enabled(self.config) and content.enabled(self.config) and plan.get('decision') != 'select_best':
                plan = content.correct_local_plan(self, clip, plan, plan_name)
            if plan.get('decision') == 'select_best' and any(c.get('receipt') and c.get('review') for c in candidates):
                self.s.event('local_stop', clip_id=cid, take=take, reason=plan.get('reason'),
                             stop_reason=plan.get('stop_reason','legacy_model_stop'),
                             remaining_issues=[{'take':c['take'],'issues':candidate_quality(c).get('unresolved_findings',[])} for c in candidates if c.get('review')])
                break
            if completion_flow.enabled(self.config) and existing is None:
                plan = completion_flow.compile_plan(self, clip, plan)
            applied = plan_name + '_assets'
            if not self.s.data.get(applied):
                self.asset_updates(plan.get('asset_updates', []), operation=plan_name+'/assets')
                self.s.data[applied] = True
                self.s.save()
            if clip.get('_replan_direction') or clip.get('_replan_endpoints'):
                # Optional asset operations modify the stored future clip. Re-project
                # after them to keep the new image/voice bindings in the actual take.
                current = next(c for c in self.s.data['plan']['clips'] if c['id'] == cid)
                clip = production_restage.resolve(self, completion_flow.execution_clip(self, current))
                if self.config.get("shooting_director"):
                    clip = shooting_director.direct(self, clip)
                self._completion_clip = clip
            self.ensure_assets()
            from . import completion_memory
            if completion_memory.enabled(self.config) and existing is None:
                plan['asset_ids'] = completion_flow.planned_reference_ids(self, clip, plan)
            caption = plan.get('caption')
            if not isinstance(caption, str) or not caption.strip():
                caption = json.dumps(clip, ensure_ascii=False)
                if not binding_contract.enabled(self.config):
                    self.s.warning(plan_name, 'Using retained model-authored clip description; enhanced caption unavailable')
            duration = seconds(plan.get('seconds'), clip['seconds'])
            if binding_contract.enabled(self.config):
                duration = max(duration, clip.get('minimum_seconds', 4))
            duration_budget.local(self,clip,duration)
            if clip.get('director_beats') and existing is None:
                plan['asset_ids'] = list(dict.fromkeys([*plan.get('asset_ids', clip['asset_ids']), *self.resolve_character_anchors(clip).get('continuity_refs', [])]))
            references = deepcopy(existing['references']) if existing is not None else self.references(plan.get('asset_ids', clip['asset_ids']), plan)
            capture_clip = clip
            image_fallbacks = []
            if existing is None:
                try:
                    capture_clip,references=self.capture_references(references,clip,plan,image_fallbacks)
                except (production_assets.RejectedStateImage, production_camera.RejectedEndpointImages) as exc:
                    # A failed optional retake must not strand previously reviewed footage.
                    if not completion_flow.enabled(self.config) or not any(
                            c.get('receipt') and c.get('review') and c.get('plan_revision') == self.s.data['plan_revision']
                            for c in candidates):
                        raise
                    self.s.event('retake_assets_exhausted', clip_id=cid, take=take, reason=str(exc))
                    break
            requested = plan.get('asset_ids', clip['asset_ids'])
            if not completion_flow.enabled(self.config) and existing is None and isinstance(requested, list) and requested != [r['id'] for r in references]:
                bound = self.artifact(f'caption_binding_{cid}_{take}', lambda: self.advisory(
                    f'caption_binding/{cid}/{take}', self.prompt(prompts.CAPTION_BINDING),
                    {'clip': clip, 'proposed_caption': caption, 'actual_reference_bindings': reference_labels(references),
                     'h3_guide': self.guide}))
                if isinstance(bound.get('caption'), str) and bound['caption'].strip():
                    caption = bound['caption']
                else:
                    self.s.warning(plan_name, 'Reference selection changed; caption binding correction unavailable, retaining model target for real review')
            source = wardrobe_continuity.apply_to_source({**deepcopy(capture_clip), 'seconds': duration},references)
            source.pop('reference_image_fallbacks', None)  # Only the host binder can record an omission.
            if image_fallbacks:
                source['reference_image_fallbacks'] = image_fallbacks
            if shot_policy.enabled(self.config) and isinstance(plan.get('shot_design'), dict):
                source['shot_design'] = deepcopy(plan['shot_design'])
            if existing is None:
                caption = shot_policy.effective_caption(caption, source, self.config)
                compilation = None
                if evidence_policy.enabled(self.config):
                    caption, compilation = evidence_policy.compile_caption(caption, source)
                existing = {'take': take, 'plan': plan, 'caption': caption, 'source_clip': source,
                            'dialogue_integrity_version': self.config.get('completion_policy', {}).get('dialogue_integrity'),
                            'references': references, 'plan_revision': self.s.data['plan_revision']}
                if compilation is not None:
                    existing.update(caption_compilation=compilation, generation_policy_version=evidence_policy.VERSION)
                if binding_contract.enabled(self.config):
                    try:
                        caption, binding = binding_contract.compile(source, references, self.config, plan, film_style=getattr(self,'film_visual_style',None))
                    except voice_lineage.VoiceLineageError as exc:
                        raise Pending('Host voice lineage validation failed: '+str(exc),status='needs_binding_clarification') from exc
                    except ValueError as exc:
                        binding_error = str(exc)
                        def validate_binding(value):
                            corrected_plan = {**plan, 'render_spec':value.get('render_spec'), 'dialogue_timeline':value.get('dialogue_timeline')}
                            binding_contract.compile(source, references, self.config, corrected_plan, film_style=getattr(self,'film_visual_style',None))
                            return value
                        try:
                            corrected = self.artifact(plan_name+'_binding_correction', lambda:self.models.json(
                                plan_name+'/binding_correction', self.prompt(prompts.LOCAL_EVIDENCE),
                                {'current_source_event':source,'previous_local_plan':plan,'actual_reference_bindings':reference_labels(references),
                                 'binding_error':binding_error,'instruction':'Return render_spec and dialogue_timeline only. Preserve current source dialogue, roles, duration and references; no free reference labels.'},
                                max_tokens=6000,validate=validate_binding))
                            validate_binding(corrected)
                            plan = {**plan, 'render_spec':corrected['render_spec'], 'dialogue_timeline':corrected['dialogue_timeline']}
                            caption,binding=binding_contract.compile(source,references,self.config,plan,film_style=getattr(self,'film_visual_style',None))
                        except (ValueError,Unavailable) as error:
                            raise Pending('Bounded generation binding correction unresolved: '+str(error),status='needs_binding_clarification') from error
                    existing.update(caption=caption, binding_contract=binding, plan=plan)
                    existing['proposed_caption_compilation']=existing.pop('caption_compilation',None)
                if shot_policy.enabled(self.config):
                    existing['editing_intent'] = shot_policy.intent(source, self.config)
                if completion_flow.enabled(self.config):
                    existing['intervention']=completion_flow.candidate_intervention(self,clip,existing,candidates)
                    if plan.get('coverage_retry') and any(
                        p.get('receipt') and p.get('review') and
                        (p.get('intervention') or {}).get('request_conditions_sha256')==existing['intervention']['request_conditions_sha256']
                        for p in candidates) and not plan.get('speech_retake_framing'):
                        self.s.event('duplicate_visual_retry_skipped',clip_id=cid,take=take,
                                     conditions_sha256=existing['intervention']['request_conditions_sha256'])
                        break
                candidates.append(existing)
                self.s.save()
                if image_fallbacks:
                    self.s.event('reference_image_fallback', clip_id=cid, take=take, fallbacks=image_fallbacks)
            self.registry.used(existing['references'], cid, take)
            self.s.status('running', stage='clip.render', clip_id=cid, take=take)
            try:
                if not existing.get('receipt'):
                    attempt_budget.admit_gpu(self.s, self.config, cid, take)
                    existing['receipt'] = self.media.render(f'{cid}_take_{take}', existing['caption'],
                        existing['source_clip']['seconds'], existing['references'], seed=10000 + int(cid.rsplit('_', 1)[1]) * 100 + take,
                        **({'dialogue_source':existing['source_clip']} if existing.get('generation_policy_version')==evidence_policy.VERSION else {}),
                        **({'binding':existing['binding_contract']} if existing.get('binding_contract') else {}))
                    if completion_flow.enabled(self.config) and existing.get('intervention'):
                        operation=existing['intervention']
                        request=self.s.run/'media/videos'/f'{cid}_take_{take}'/'request.json'
                        operation.update(status='executed',media_sha256=existing['receipt']['sha256'],
                            audio_sha256=existing['receipt'].get('audio_sha256'),
                            actual_request_sha256=sha(request) if request.is_file() else None)
                    self.s.save()
                    self.s.event('media_completed', clip_id=cid, take=take, receipt=existing['receipt'])
            except Unavailable as exc:
                existing['technical_failure'] = str(exc)
                self.s.save()
                self.s.warning(f'{cid}/take_{take}', exc)
                failed_observation={'clip': existing['source_clip'], 'caption': existing['caption'], 'references': existing['references'], 'reason': str(exc)}
                from . import completion_memory
                if completion_memory.enabled(self.config):
                    completion_memory.export(self,f'{cid}/take_{take}/technical_failure','technical_failure',failed_observation)
                else:
                    self.memory.record('local', f'{cid}/take_{take}/technical_failure', 'technical_failure',failed_observation)
                if isinstance(exc,RuntimeUnavailable):
                    raise Pending('Local runtime failure retained; no content retry in the unchanged runtime: '+str(exc),status='needs_runtime_repair') from exc
                continue
            receipt = existing['receipt']
            if completion_flow.enabled(self.config):
                completion_plan.prepare(self)
            duration_budget.local(self,clip,receipt['seconds'],receipt)
            media = [{'path': receipt['path'], 'label': 'Current actual video to judge'},
                     {'path': receipt['audio_path'], 'label': 'Current actual native soundtrack; listen for exact dialogue'}]
            if self.s.data['selected']:
                media.append({'path': self.s.data['selected'][-1]['receipt']['path'], 'label': 'Previous selected clip for continuity only'})
            media += [{'path': r['path'], 'label': 'Actual requested identity/setting reference: ' + r['id']}
                      for r in existing['references'] if r['kind'] == 'image'][:3]
            self.s.status('running', stage='clip.review', clip_id=cid, take=take)
            if self.feedback_enabled:
                closed_loop.bind_review_protocol(self.s,cid,existing,self.config.get('review_system',{}).get('observation_protocol'),
                    evidence_policy=self.config.get('review_system',{}).get('evidence_policy'))
                applicability.bind(self.s,cid,existing,self.config)
                self.s.save()
                review = self.artifact(f'review_{cid}_{take}', lambda: (completion_review.review(self, cid, existing)
                    if completion_flow.enabled(self.config) and completion_review.can_start(self,cid,take) else ReviewPanel(self).review(cid, existing)))
            else:
                review = self.artifact(f'review_{cid}_{take}', lambda: self.advisory(f'review/{cid}/{take}', self.prompt(prompts.VIDEO_REVIEW),
                    {'target': existing['source_clip'], 'caption_is_only_a_target': existing['caption'],
                     'reference_assets': [{'id': r['id'], 'description': r.get('description')} for r in existing['references']]},
                    provider='gemini', media=media, max_tokens=7000, validate=validate_video_review))
            if production_camera.enabled(self.config) and (
                receipt.get('protected_endpoint') or receipt.get('protected_first_endpoint')
                or existing['source_clip'].get('endpoint_route_recovery')
            ):
                observation=production_camera.inspect_process(self,existing['source_clip'],receipt)
                review=production_camera.add_process_finding(review,observation)
            if production_camera.enabled(self.config):
                review=production_camera.review_shoulder(self,existing,review)
            existing['review'] = review
            self.ensure_voice_observation(existing)
            if dialogue_integrity.enabled(self.config):
                existing['dialogue_integrity_audit'] = dialogue_integrity.audit_candidate(existing)
            existing['quality'] = candidate_quality(existing)
            self.s.save()
            self.learn_local(cid, candidates, existing)
            observed = {'clip': existing['source_clip'], 'caption': existing['caption'], 'references': existing['references'],
                        'receipt': receipt, 'review': review, 'quality': existing['quality']}
            if completion_flow.enabled(self.config):
                completion_flow.record_observation(self, f'{cid}/take_{take}/review', observed)
            else:
                self.memory.record('local', f'{cid}/take_{take}/review', 'observed_candidate', observed)
            self.s.event('review_completed', clip_id=cid, take=take, quality=existing['quality'])
            if existing['quality']['ok']:
                break
        usable = [c for c in candidates if c.get('receipt') and c.get('review')]
        if speech_contract.enabled(self.config) and not completion_flow.enabled(self.config):
            eligible = [c for c in usable if candidate_quality(c)['ok']]
            if not eligible:
                write(self.s.run / 'drafts' / (cid + '.json'), {'clip_id':cid,'candidates':[{'take':c['take'],'quality':candidate_quality(c)} for c in usable], 'release_blocked':True})
                raise Pending('All retained candidates have unresolved content; saved as draft, not accepted: ' + cid, status='content_release_blocked')
            usable = eligible
        if not usable:
            raise Unavailable(f'All {attempt_budget.limit(self.config)} authorized candidate slots lack usable media: {cid}; original history retained')
        if completion_flow.enabled(self.config):
            eligible = completion_flow.releasable_candidates(usable)
            best = completion_flow.choose(eligible)
            selection = {'take':best['take'],'reason':'Host selects retained actual media by acceptance, confirmed defects and remaining uncertainties; content warnings preserved.'}
        else:
            selection = None
            if self.feedback_enabled and len(usable) > 1:
                selection = self.artifact(f'selection_{cid}', lambda: self.advisory(f'selection/{cid}', self.prompt(prompts.FEEDBACK_SELECTION),
                    {'target': clip, 'candidates': [{'take': c['take'], 'review': evidence_policy.memory_view(c['review']) if evidence_policy.enabled(self.config) else c['review'], 'quality': evidence_policy.memory_view(candidate_quality(c)) if evidence_policy.enabled(self.config) else candidate_quality(c), **({'actual_media_facts':evidence_policy.media_facts(c)} if evidence_policy.enabled(self.config) else {})} for c in usable],
                     'runtime_capabilities':attempt_budget.capabilities(self.s,cid),
                     'selection_is_not_candidate_acceptance':True}))
                best = next((c for c in usable if c['take'] == selection.get('take')),
                            max(usable,key=lambda c:(candidate_quality(c)['ok'],c['take'])))
                if not any(c['take'] == selection.get('take') for c in usable):
                    best['selection_uncertainty'] = 'Selection unavailable; retained best known acceptance status then latest real candidate; selection remains uncertain'
            else:
                best = max(usable, key=lambda c: (candidate_quality(c)['ok'], candidate_quality(c)['rank'] or -1))
        selected = {'clip': deepcopy(best['source_clip']), 'take': best['take'], 'receipt': best['receipt'],
                    'review': best['review'], 'quality': candidate_quality(best),
                    'candidate_count': len(candidates), 'plan_revision': best['plan_revision']}
        if content.closed_loop_enabled(self.config):
            selected['selection_record'] = {'selected_take':best['take'],
                'candidate_decision':best['review'].get('feedback_decision',{}).get('decision'),
                'selection_reason':selection.get('reason') if selection else 'Selected retained real candidate by quality status',
                'remaining_issues':selected['quality'].get('unresolved_findings',[]),
                'stop_reason':'accepted' if selected['quality']['ok'] else 'attempts_exhausted' if attempt_budget.capabilities(self.s,cid)['remaining_unreserved_slots']==0 else 'model_stopped_with_issues',
                'all_candidates_retained':True, 'selection_does_not_rewrite_review':True}
        if best.get('selection_uncertainty'):
            selected['selection_uncertainty'] = best['selection_uncertainty']
            selected['quality']['ok'] = False
            selected['quality']['quality_status'] = 'draft/needs_review'
        if best.get('voice_observation') is not None:
            selected['voice_observation'] = deepcopy(best['voice_observation'])
        if best.get('editing_intent') is not None:
            selected['editing_intent'] = deepcopy(best['editing_intent'])
        if not any(s['clip']['id'] == cid for s in self.s.data['selected']):
            self.s.data['selected'].append(selected)
            if not shot_policy.enabled(self.config):
                try:
                    audio = self.media.native_audio_asset(cid, best['receipt'])
                    self.s.data['assets'][audio['id']] = {'spec': audio, 'versions': [audio], 'pending_prompt': None}
                except Unavailable as exc:
                    self.s.warning(cid + '/optional_audio_reference', exc)
            if not shot_policy.enabled(self.config) and hasattr(self.media, 'continuity_assets'):
                try:
                    for asset in self.media.continuity_assets(cid, best['receipt']):
                        self.registry.declare(asset['id'], asset)
                        self.s.data['assets'][asset['id']]['pending_prompt'] = None
                        self.registry.publish(asset['id'], asset)
                except Unavailable as exc:
                    self.s.warning(cid + '/optional_continuity', exc)
            if completion_flow.enabled(self.config):completion_flow.realized_prefix(self)
            self.registry.save()
            self.s.event('clip_selected', clip_id=cid, take=best['take'], quality=selected['quality'])

    def learn_local(self, cid, candidates, current):
        if completion_flow.enabled(self.config):
            return completion_flow.learn(self, cid, candidates, current)
        if any(l.get('clip_id')==cid and l.get('take')==current['take'] for l in self.s.data['local_lessons']):
            return
        previous = [c for c in candidates if c.get('review') and c['take'] < current['take']]
        if not previous:
            return
        parent = previous[-1]
        protocol_changed=(parent['review'].get('observation_protocol') != current['review'].get('observation_protocol')
            or parent['review'].get('review_context',{}).get('evidence_policy') != current['review'].get('review_context',{}).get('evidence_policy')
            or parent['review'].get('review_context',{}).get('applicability_contract') != current['review'].get('review_context',{}).get('applicability_contract'))
        if self.feedback_enabled:
            comparison = self.artifact(f'comparison_{cid}_{current["take"]}', lambda: self.advisory(
                f'comparison/{cid}/{current["take"]}', prompts.FEEDBACK_COMPARISON,
                {'parent': {'take': parent['take'], 'review': evidence_policy.memory_view(parent['review']) if evidence_policy.enabled(self.config) else parent['review'], 'media_sha256': parent['receipt']['sha256'], **({'actual_media_facts':evidence_policy.media_facts(parent)} if evidence_policy.enabled(self.config) else {})},
                 'current': {'take': current['take'], 'review': evidence_policy.memory_view(current['review']) if evidence_policy.enabled(self.config) else current['review'], 'media_sha256': current['receipt']['sha256'], **({'actual_media_facts':evidence_policy.media_facts(current)} if evidence_policy.enabled(self.config) else {})}}))
            distinct = parent['receipt']['sha256'] != current['receipt']['sha256']
            improved = (distinct and comparison.get('outcome') == 'improved'
                        and bool(comparison.get('resolved_findings')) and bool(comparison.get('evidence'))
                        and not comparison.get('regressions')
                        and (not content.enabled(self.config) or (candidate_quality(current)['ok'] and not current['review'].get('content_conflicts'))))
            lesson = {'clip_id': cid, 'parent_take': parent['take'], 'take': current['take'],
                'review_system': 'feedback', 'lesson': comparison.get('lesson'),
                'evidence': 'opinion_supported_media_improvement' if improved else 'unconfirmed_hypothesis',
                'opinion_comparison': comparison, 'distinct_media': distinct,
                'components': {'caption': parent['caption'] != current['caption'],
                    'duration': parent['source_clip']['seconds'] != current['source_clip']['seconds'],
                    'references': parent['references'] != current['references']},
                'parent_media_sha256': parent['receipt']['sha256'], 'media_sha256': current['receipt']['sha256'],
                'before_scores': review_scores(parent['review']), 'after_scores': review_scores(current['review']),
                'source_run': str(self.s.run), 'causal_claim': 'none; model opinion comparison, seeds and components may differ'}
            if content.closed_loop_enabled(self.config):
                lesson.update(closed_loop.comparison_credit(parent,current,comparison,candidate_quality(current)))
                lesson['observer_protocol_changed']=protocol_changed
                if protocol_changed:
                    lesson.update(evidence='protocol_changed_comparison_not_confirmed',success_template=False)
            if not any(l['clip_id'] == cid and l['take'] == current['take'] for l in self.s.data['local_lessons']):
                self.s.data['local_lessons'].append(lesson)
                self.memory.record('local', f'{cid}/take_{current["take"]}/comparison', lesson['evidence'], lesson)
                self.s.save()
            return
        a, b = review_scores(parent['review']), review_scores(current['review'])
        from .storage import score
        both_na = set(candidate_quality(parent)['not_applicable_dimensions']).intersection(candidate_quality(current)['not_applicable_dimensions'])
        dims = [d for d in DIMENSIONS if d not in both_na]
        distinct = parent['receipt']['sha256'] != current['receipt']['sha256']
        comparable = all(score(a.get(d)) and score(b.get(d)) for d in dims)
        improved = distinct and comparable and all(b[d] >= a[d] for d in dims) and any(b[d] > a[d] for d in dims)
        duration_changed = parent['source_clip']['seconds'] != current['source_clip']['seconds']
        reference_changed = parent['references'] != current['references']
        lesson = {'clip_id': cid, 'parent_take': parent['take'], 'take': current['take'],
                  'lesson': current['plan'].get('lesson') or current['plan'].get('reason'),
                  'evidence': 'observed_local_nonregression_improvement' if improved else 'unconfirmed_hypothesis',
                  'components': {'caption': parent['caption'] != current['caption'], 'duration': duration_changed, 'references': reference_changed},
                  'causal_claim': 'none; seeds differ and multiple components may change',
                  'parent_media_sha256': parent['receipt']['sha256'], 'media_sha256': current['receipt']['sha256'],
                  'before_scores': a, 'after_scores': b, 'source_run': str(self.s.run)}
        if not any(l['clip_id'] == cid and l['take'] == current['take'] for l in self.s.data['local_lessons']):
            self.memory.record('local', f'{cid}/take_{current["take"]}/comparison', lesson['evidence'], lesson)
            self.s.data['local_lessons'].append(lesson)
            self.s.save()
            path = Path(self.config['lite_root']) / 'memory/lessons.jsonl'
            path.parent.mkdir(exist_ok=True)
            with path.open('a') as stream:
                stream.write(json.dumps(lesson, ensure_ascii=False) + '\n')

    def global_checkpoint(self):
        if completion_flow.enabled(self.config):
            return completion_flow.global_checkpoint(self)
        if content.enabled(self.config):
            return content.global_checkpoint(self)
        count = len(self.s.data['selected'])
        if count == 0 or count % 3 or count in self.s.data['checkpoints']:
            return
        suffix = self.s.data['plan']['clips'][count:]
        if not suffix:
            self.s.data['checkpoints'].append(count)
            self.s.save()
            self.s.event('final_checkpoint_archived', selected_clips=count, whole_film_review='not_requested')
            return
        result = self.artifact(f'global_{count}', lambda: self.advisory(f'global/{count}', self.prompt(prompts.GLOBAL + (prompts.GLOBAL_FEEDBACK if self.feedback_enabled else '')),
            {'source': self.source, 'planned_suffix': suffix, 'actual_assets': self.catalog(),
             'unavailable_assets': self.registry.unavailable(),
             'actual_prefix': [{'clip': s['clip'], 'review': s['review'], 'quality': s['quality']} for s in self.s.data['selected']],
             'previous_global_lessons': self.s.data['global_lessons'][-5:],
             'feedback_to_address': [{'clip_id': s['clip']['id'], 'unresolved_findings': s['quality'].get('unresolved_findings', []),
                 'global_feedback': s['review'].get('feedback_decision', {}).get('global_feedback', [])}
                 for s in self.s.data['selected'] if s['quality'].get('unresolved_findings') or s['review'].get('feedback_decision', {}).get('global_feedback')],
             'retrieved_experience': self.memory.retrieve('global', {'source': self.source, 'suffix': suffix,
                 'observed_reviews': [s['review'] for s in self.s.data['selected'][-3:]]}, f'global/{count}'),
             'target_total_seconds': self.config.get('target_seconds', 300),
             'actual_prefix_seconds': sum(s['receipt']['seconds'] for s in self.s.data['selected'])}, max_tokens=24000))
        if result.get('decision') == 'revise':
            try:
                changed = clips(result.get('suffix'), start=count)
                self.s.data['plan']['clips'] = [deepcopy(s['clip']) for s in self.s.data['selected']] + changed
                self.s.data['plan_revision'] += 1
                self.asset_updates(result.get('asset_updates', []))
                write(self.s.run / 'plans' / f'revision_{self.s.data["plan_revision"]}.json', self.s.data['plan'])
                self.s.event('global_revision_applied', selected_prefix_frozen=count, suffix_clips=len(changed),
                             plan_revision=self.s.data['plan_revision'], analysis=result.get('analysis'))
            except (ValueError, TypeError) as exc:
                self.s.warning(f'global/{count}', f'Keeping executable prior suffix; proposal shape unusable: {exc}')
        lessons = result.get('lessons') if isinstance(result.get('lessons'), list) else []
        self.s.data['global_lessons'].append({'selected_count': count, 'lessons': lessons,
            'observed_gaps': result.get('observed_gaps'), 'feedback_dispositions': result.get('feedback_dispositions', []),
            'evidence': 'plan_proposal_not_yet_validated_by_future_media'})
        self.memory.record('global', f'global/{count}/proposal', 'unvalidated_global_proposal',
            {'selected_prefix': count, 'proposal': result, 'plan_revision': self.s.data['plan_revision'],
             'frozen_prefix_media': [s['receipt'].get('sha256') for s in self.s.data['selected']]})
        if count >= 6:
            self.memory.record('global', f'global/{count-3}/followup', 'observed_followup_not_causal_proof',
                {'prior_checkpoint': count-3, 'actual_followup': self.s.data['selected'][-3:],
                 'comparison_limit': 'Future clips have no observed before-version; no improvement attribution'})
        self.s.data['checkpoints'].append(count)
        self.s.save()
        self.ensure_assets()

    def run(self):
        if self.config.get('selective_repair'):
            from .repair_run import run
            return run(self)
        self.repair_retained_decisions()
        if self.config.get('studio_validate_only'):
            (self.s.run/'validation-only.lock').touch()
        self.refresh_quality()
        self.plan()
        if completion_flow.enabled(self.config):
            chosen = {s['clip']['id'] for s in self.s.data['selected']}
            self._completion_clip = next((c for c in self.s.data['plan']['clips'] if c['id'] not in chosen), None)
        if self.config.get('studio_full_preflight'):
            from .full_precheck import inspect_all
            inspect_all(self)
        else:
            self.ensure_assets()
            if self.s.data.get('plan',{}).get('real_media_gate') and not self.s.data.get('selected'):
                from .production_sound import preflight
                preflight(self)
        while True:
            self.s.check_stop()
            if completion_flow.enabled(self.config):
                completion_plan.prepare(self)
            self.global_checkpoint()
            selected = {s['clip']['id'] for s in self.s.data['selected']}
            clip = next((c for c in self.s.data['plan']['clips'] if c['id'] not in selected), None)
            if clip is None:
                break
            if completion_flow.enabled(self.config):
                self._completion_clip = clip
                self.ensure_assets()
                # Lazy canonical voices can change speech timing. Commit any
                # lossless revision before local planning or a GPU claim, then
                # reselect the current clip from the authoritative plan.
                if completion_plan.prepare(self):
                    continue
            self.render_clip(clip)
        self.s.status('running', stage='film.assemble')
        self.s.event('final_checkpoint_archived', selected_clips=len(self.s.data['selected']), whole_film_review='not_requested')
        duration_budget.final(self.config,self.s.data['selected'])
        duration_budget.record(self,[],self.s.data['selected'])
        delivery = self.media.assemble(self.s.data['selected'])
        from . import completion_memory
        if completion_memory.enabled(self.config):
            completion_memory.followup(self,len(self.s.data['selected']))
        ok = all(s['quality']['ok'] for s in self.s.data['selected'])
        record_result={'scope':'global','type':'observed_segment_results_no_whole_film_judge','value':{'selected_media': [{'clip_id': s['clip']['id'], 'media_sha256': s['receipt']['sha256'],
                                'quality': s['quality']} for s in self.s.data['selected']],
             'actual_seconds': delivery.get('seconds'), 'whole_film_semantic_score': None}}
        if completion_flow.enabled(self.config):
            completion_flow.record_observation(self,'film/observed_result',record_result)
        else:
            self.memory.record('global','film/observed_result',record_result['type'],record_result['value'])
        report = {'delivery': delivery, 'quality_status': 'OK' if ok else 'draft/needs_review',
                  'clips': self.s.data['selected'], 'warnings': self.s.data['warnings'],
                  'counts': self.s.data['counts'], 'usage': self.s.data['usage'],
                  'local_content_rsi': self.s.data['local_lessons'], 'global_content_rsi': self.s.data['global_lessons'],
                  'content_acceptance_scope':'selected_shot_observation_contract_not_independent_whole_story_judgment',
                  'narrative_acceptance_passed':None,
                  'memory_scope':self.config.get('memory_policy',{}).get('scope','within_story'),
                  'r3_execution':{
                      'local_interventions':[{k:c['intervention'].get(k) for k in ('intervention_id','kind','status','actual_request_sha256','media_sha256')}
                          for items in self.s.data['candidates'].values() for c in items if c.get('intervention')],
                      'global_patch_receipts':self.s.data.get('replan_receipts',{}),
                      'observed_outcome_is_not_causal_proof':True},
                  'source_sha256': sha(self.s.run / 'source.txt'), 'whole_film_review': 'not_requested',
                  'whole_film_semantic_score': None, 'source_code_rsi': False,
                  'cost_note': 'Original native usage and worker counts retained; unknown currency costs are null, not zero.'}
        if 'staged_preparation' in self.s.data:
            report['preparation_usage'] = self.s.data['staged_preparation']
            report['counts_scope'] = 'Native video production. Prior stage requests, counts and episodes appear in preparation_usage.'
        report.update(framework='R3', asset_registry=str(self.s.run / 'asset_registry.json'),
                      memory_consumption=self.s.data['memory_consumption'], review_system=deepcopy(self.config.get('review_system')),
                      editing_policy=deepcopy(self.config.get('editing_policy')),
                      asset_action_receipts=deepcopy(self.s.data.get('asset_action_receipts',{})),
                      protocol_migrations=deepcopy(self.config.get('protocol_migrations',[])))
        if completion_flow.enabled(self.config):
            report.update(completion_policy=self.config['completion_policy'],
                completion_asset_receipts=deepcopy(self.s.data.get('completion_asset_receipts',{})),
                completion_experience_consumption=deepcopy(self.s.data.get('completion_experience_consumption',{})), technical_completion=True,
                content_acceptance_passed=ok, completion_plan_revisions=deepcopy(self.s.data.get('completion_plan_revisions',[])),
                deferred_optional_assets=deepcopy(self.s.data.get('completion_deferred_assets',{})))
        if self.config.get('director_handoff'):
            from . import sound_stage
            report['audio_review_required']=sound_stage.flags(self.s.data['selected'])
            if report['audio_review_required']:
                ok=False
                report['quality_status']='draft/needs_review'
        if drama.active(self.config) and self.config.get('post_score', False):
            self.s.status('running', stage='film.post_score')
            report['post_score'] = drama_score.after_dry_delivery(self, delivery)
        if self.config.get('director_handoff') and self.config.get('auto_cut_preview',True) and not self.config.get('post_score'):
            try:
                from .auto_cut import preview
                report['auto_cut']=preview(self.config,self.s.data['selected'],self.s.run/'auto_cut')
            except Exception as exc:
                # A derivative must never invalidate a delivered, verified master.
                report['auto_cut']={'status':'preview_unavailable','error':str(exc)[:400],'master_unchanged':True}
        report['attempt_budget_resets'] = deepcopy(self.s.data.get('attempt_budget_resets', {}))
        report['applicability_repair_receipts'] = deepcopy(self.s.data.get('applicability_repair_receipts', {}))
        write(self.s.run / 'report.json', report)
        self.s.data['delivery'] = delivery
        self.s.status('completed' if ok else 'completed_with_warnings', stage='film.finished', path=delivery['path'])
        return report

    def partial_result(self, reason):
        """A prefix export is explicitly incomplete and never replaces final."""
        value = {'status': 'incomplete', 'reason': str(reason),
                 'selected_clip_count': len(self.s.data['selected']),
                 'planned_clip_count': len(self.s.data.get('plan', {}).get('clips', [])),
                 'counts': deepcopy(self.s.data['counts']), 'delivery': None}
        if 'staged_preparation' in self.s.data:
            value['preparation_usage']=self.s.data['staged_preparation']
        if self.s.data['selected']:
            try:
                value['delivery'] = self.media.assemble(self.s.data['selected'], partial=True)
            except Exception as exc:
                value['export_error'] = {'type': type(exc).__name__, 'message': str(exc)}
                self.s.event('partial_export_failed', **value['export_error'])
        write(self.s.run / 'partial_report.json', value)
        self.s.event('incomplete_result_preserved', **value)
        return value
