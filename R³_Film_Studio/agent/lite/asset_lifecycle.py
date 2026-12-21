"""Required-asset readiness and exact owned-worker handoff for server stories."""
from copy import deepcopy
from pathlib import Path
import hashlib,json,math,time
from .storage import Pending, Unavailable, read, sha, write
from .audio_parameters import tts_language
from . import task_parameters

VERSION='asset_worker_lifecycle'
CALIBRATION='independent_voice_calibration'
CALIBRATION_REVIEW_GUIDE = '''
For independent_voice_calibration the requested text is a neutral calibration
utterance, not scene dialogue. Assess its actual text, stable single-speaker identity,
intelligibility, naturalness and absence of background music. Scene text and dramatic
scene transitions are outside this sample's purpose: do not fail it for not speaking
scene dialogue or performing a scene action. Record unvalidated dramatic performance
separately, never as a validated capability. Actual timbre, speech, noise, music or
multi-speaker defects still remain defects. Return background_music as boolean or null.
'''

def enabled(config):return config.get('execution_contract')==VERSION

def calibration_spec(spec,config):
    spec=task_parameters.voice_spec(spec,config)
    from . import voice_audition
    if voice_audition.applies(spec, config):
        return voice_audition.calibration(voice_audition.cast_sample(spec,config))
    if not enabled(config) or spec.get('role')!='voice' or spec.get('generator','voice_design') not in ('voice_design','voice_clone'):
        return deepcopy(spec)
    language=tts_language(spec.get('language')).lower()
    text=spec.get('calibration_text')
    if text is None:
        if language not in ('zh','chinese','中文','en','english'):
            raise Unavailable('This voice language needs explicit independent calibration_text')
        text=('早晨的风吹过窗前，我把桌上的书轻轻合上。请慢慢说，把事情清清楚楚地告诉我。' if language in ('zh','chinese','中文') else
              'The morning breeze comes through the open window. I close the book on the table and listen carefully. Please take your time and tell me what happened.')
    if not isinstance(text,str) or len(text.strip())<20:
        raise Unavailable('Independent voice calibration text is missing or too short; revise its input, never pad or loop the waveform')
    return {**deepcopy(spec),'scene_text':spec.get('scene_text',spec.get('text')),'text':text.strip(),'calibration_policy':CALIBRATION,
            'calibration_purpose':'clean canonical timbre sample; not dialogue added to the film'}


def review_target(spec, config):
    """Expose the text actually generated, without a competing scene-text target."""
    target = calibration_spec(spec, config)
    if target.get('calibration_policy') == CALIBRATION:
        target.pop('scene_text', None)
        target['review_scope'] = 'calibration text, identity and purity; scene performance unvalidated'
    return target


def normalize_voice_review(review):
    """Only unambiguous wire-type aliases; preserve original replies and defects."""
    result = deepcopy(review)
    value = result.get('background_music')
    if isinstance(value, str) and value.strip().lower() in ('none', 'false', 'true'):
        result['background_music'] = value.strip().lower() == 'true'
        result['protocol_normalization'] = {
            'version': 'voice_boolean_alias', 'original_review': deepcopy(review),
            'conversions': [{'field': 'background_music', 'original': value,
                             'effective': result['background_music']}],
            'content_rejudged': False}
    return result


def input_digest(row):
    spec=calibration_spec(row['spec'],{'execution_contract':VERSION,'audio_provider':{'voice_design_backend':row.get('voice_design_backend')}})
    values={k:spec.get(k) for k in ('generator','text','calibration_policy','language','reference_asset_id','path','seconds')}
    values['prompt']=row.get('pending_prompt') or spec.get('prompt') or spec.get('description')
    return hashlib.sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def admit_pending(row):
    if row.get('dependency_state')=='blocked' and row.get('blocked_input_sha256')==input_digest(row):
        raise Pending('Required asset has retained failed candidates; supply a corrected distinct asset revision, not repeated resume',status='needs_asset_repair')

def candidate_takes(agent,ident,row,*,managed=None):
    """The same host-owned limit for base images. Legacy/explicit grants keep their original scope."""
    from . import character_stages, asset_fallback
    if managed is None:
        managed = asset_fallback.applies(agent,row)
    stage_takes = character_stages.candidate_takes(agent,ident,row)
    if stage_takes is not None:
        return stage_takes
    if managed:
        return tuple(range(1,asset_fallback.budget(agent.config)+1))
    permit=agent.config.get('asset_attempt_exception') or {}
    if permit.get('asset_id')!=ident:
        admit_pending(row)
        return (1,2)
    agent.s.check_stop()
    path=Path(permit.get('receipt',''))
    if not path.is_file() or sha(path)!=permit.get('sha256'):
        raise Pending('Asset exception receipt is missing or changed',status='needs_configuration')
    receipt=read(path)
    version=row.get('pending_version')
    originals={k:row.get('lifecycle_attempts',{}).get(k) for k in ('1/1','1/2')}
    digest=hashlib.sha256(json.dumps(originals,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    valid=(receipt.get('version')=='one_asset_candidate_exception'
           and receipt.get('explicit_user_approval') is True
           and receipt.get('run')==str(agent.s.run.resolve())
           and receipt.get('asset_id')==ident and receipt.get('asset_version')==version==1
           and receipt.get('authorized_take')==3 and receipt.get('additional_candidates')==1
           and receipt.get('input_sha256')==row.get('blocked_input_sha256')==input_digest(row)
           and receipt.get('original_attempts_sha256')==digest
           and all(r and r.get('failure') and r.get('actual') is None for r in originals.values()))
    if not valid:
        raise Pending('Asset exception does not match the retained run/input/failures',status='needs_configuration')
    if f'{version}/3' in row.get('lifecycle_attempts',{}):
        raise Pending('The single authorized asset candidate is already terminal; no fourth slot',status='needs_asset_repair')
    claim=agent.s.run/'asset_authorizations'/(permit['sha256']+'.json')
    value={'authorization_receipt':str(path),'authorization_sha256':permit['sha256'],
           'run':str(agent.s.run.resolve()),'asset_id':ident,'asset_version':version,
           'take':3,'original_attempts_sha256':digest,'prior_attempts_retained':True}
    previous=read(claim)
    if previous is not None and previous!=value:
        raise Pending('Existing asset authorization claim differs; reconcile it',status='needs_configuration')
    if previous is None:
        write(claim,value)
        agent.s.event('explicit_asset_exception_admitted',**value)
    return (3,)

def requeue_declared(row,before):
    if before.get('dependency_state')!='blocked' or input_digest(row)==before.get('blocked_input_sha256'):return
    consumed=max(before.get('generation',0),before.get('pending_version') or 0)
    row.update(generation=consumed,pending_version=consumed+1,dependency_state='repair_requested')
    row.setdefault('repair_revisions',[]).append({'from_version':consumed,'to_version':consumed+1,'previous_input_sha256':before.get('blocked_input_sha256'),'new_input_sha256':input_digest(row)})

def voiced_seconds(observation,source_sha,duration):
    if observation.get('source_audio_sha256')!=source_sha or not isinstance(observation.get('vad'),list):
        raise Pending('Independent calibration VAD lacks its exact audio binding',status='needs_voice_observation')
    intervals=[]
    for row in observation['vad']:
        a,b=row.get('start'),row.get('end')
        if not all(isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x) for x in (a,b)) or not 0<=a<b<=duration+.001:
            raise Pending('Independent calibration VAD has invalid time windows',status='needs_voice_observation')
        intervals.append((a,b))
    merged=[]
    for a,b in sorted(intervals):
        if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
        else:merged.append((a,b))
    seconds=sum(b-a for a,b in merged)
    if seconds<2:raise Unavailable('Actual unpadded calibration speech is shorter than 2 seconds; original waveform and observation retained')
    if not isinstance(observation.get('text'),str) or not observation['text'].strip():
        raise Pending('VAD found speech but blind transcript is missing; do not regenerate for an observation gap',status='needs_voice_observation')
    return seconds

def required_ids(agent):
    from . import completion_flow
    if completion_flow.enabled(agent.config):return completion_flow.required_ids(agent)
    ids=set()
    for spec in agent.config.get('generation_contract',{}).get('cast',{}).values():
        ids.update(x for x in (spec.get('image_asset_id'),spec.get('voice_asset_id')) if x)
    for clip in agent.s.data.get('plan',{}).get('clips',[]):
        ids.update(x for x in clip.get('asset_ids',[]) if isinstance(x,str))
    return ids

def voice_report_usable(actual,review):
    review=normalize_voice_review(review)
    kind=review.get('content_type')
    from . import voice_audition
    if voice_audition.is_audition(actual):
        return voice_audition.clean_single_speaker(review)
    native=actual.get('track_type')=='synthetic_voice' and actual.get('generator') in ('voice_design','voice_clone')
    # Existing native-TTS reviews legitimately use speech; imported audio still needs explicit single-speaker evidence.
    typed=kind=='single_speaker_voice' or (kind=='speech' and native)
    return typed and review.get('background_music') is False and review.get('speaker_count',1)==1 and not any(x.get('severity') in ('major','critical') for x in review.get('findings',[]) if isinstance(x,dict))

def clarify_voice_review(agent,name,spec,actual,review,media):
    review=normalize_voice_review(review)
    if not enabled(agent.config) or spec.get('role')!='voice' or review.get('decision')!='accept':return review
    if any(x.get('severity') in ('major','critical') for x in review.get('findings',[]) if isinstance(x,dict)):return review
    if review.get('background_music') is True or review.get('speaker_count',1) not in (None,1):return review
    native=actual.get('track_type')=='synthetic_voice' and actual.get('generator') in ('voice_design','voice_clone')
    kind=review.get('content_type');gap=review.get('background_music') not in (True,False) or kind in (None,'UNKNOWN','unknown','audio') or (kind=='speech' and not native)
    from . import voice_audition
    if voice_audition.is_audition(actual):
        gap = (review.get('background_music') is None or kind not in ('single_speaker_voice','speech')
               or review.get('speaker_count') is None)
    if not gap:return review
    from . import prompts
    binding={'asset_sha256':actual['sha256'],'original_review_sha256':hashlib.sha256(json.dumps(review,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}
    operation=name+'_voice_observation_'+actual['sha256'][:12]
    review_call = voice_audition.reviewer(agent) if voice_audition.is_audition(actual) else agent.advisory
    extra=agent.artifact(operation,lambda:review_call(operation,prompts.ASSET_FEEDBACK+CALIBRATION_REVIEW_GUIDE+'\nFor this same audio only, explicitly return content_type single_speaker_voice|speech|music|noise|unknown, background_music boolean or null, speaker_count, observed_events and findings. An observation gap is not a reason for new generation.',{'original_review':review,'actual_binding':binding,'purpose':'clarify missing purity observations only; preserve actual defects'},provider='gemini',media=media,max_tokens=3500))
    extra=normalize_voice_review(extra)
    merged=deepcopy(review)
    for field in ('content_type','background_music','speaker_count'):
        if field in extra:merged[field]=extra[field]
    merged['findings']=deepcopy(review.get('findings',[]))+[x for x in extra.get('findings',[]) if x not in review.get('findings',[])]
    merged['observation_clarification']={'binding':binding,'operation':operation,'raw_clarification':deepcopy(extra),'original_review_retained':True}
    remaining=merged.get('background_music') not in (True,False) or merged.get('content_type') in (None,'UNKNOWN','unknown','audio') or (merged.get('content_type')=='speech' and not native)
    if voice_audition.is_audition(actual):
        if merged.get('speaker_count') is None:
            evidence = voice_audition.corroborated_speaker_count(actual, review, extra)
            if evidence:
                merged['speaker_count'] = evidence['speaker_count']
                merged['observation_clarification']['explicit_listening_evidence'] = evidence
        remaining = (merged.get('background_music') is None or merged.get('speaker_count') is None
                     or merged.get('content_type') in (None,'UNKNOWN','unknown','audio'))
    if remaining:raise Pending('Bounded same-asset observation remains unknown; no new generation',status='needs_asset_observation')
    return merged


def reconcile_delivery_scope(agent,ident,row,version):
    """Clarify performance-only objections against a neutral calibration recording, once."""
    from . import voice_audition as va
    spec=row.get('spec',{})
    if (version!=1 or spec.get('role')!='voice' or spec.get('id')!=ident or row.get('versions')
            or not va.applies(spec,agent.config) or ident in (agent.config.get('industrial_production') or {}).get('locked_asset_states',())
            or row.get('dependency_state')=='blocked' and row.get('blocked_input_sha256')!=input_digest(row)):return False
    from . import readiness
    flexible=readiness.enabled(agent) and bool(getattr(agent,'source','')) and ident not in (agent.config.get('industrial_production') or {}).get('locked_asset_views',())
    rec=row.get('lifecycle_attempts',{}).get('1/2',{})
    v=rec.get('actual') or {};rev=v.get('review') or {};issues=rev.get('findings')
    if (rec.get('failure') or rec.get('take')!=2 or rec.get('version')!=version or v.get('version')!=version
            or v.get('feedback_accepted') is not False or rev.get('decision')!='revise'
            or rev.get('content_type')!='single_speaker_voice' or rev.get('background_music') is not False
            or type(rev.get('speaker_count'))!=int or rev['speaker_count']!=1
            or not isinstance(issues,list) or not issues or not all(isinstance(f,dict) and
                (f.get('category') in ('style_mismatch','delivery_style','emotional_delivery','performance_style') or flexible and f.get('category') in ('voice_timbre','voice_delivery_style','slight_emotion','slight_inflection','slight_pace','short_pause'))
                and f.get('severity') in ('minor','major') for f in issues)
            or not va.is_audition(v) or not va.exact_calibration_observed(v)):return False
    p=v['provenance'];b=p.get('portrait_binding') or {};path=Path(v['path'])
    portrait=va.portrait_id(spec,agent.config)
    image=usable_version(agent.s.data['assets'].get(portrait,{}))
    if (not image or b.get('portrait_id')!=portrait or b.get('asset')!=ident or b.get('speaker')!=spec.get('speaker')
            or image['sha256']!=b.get('portrait_sha256') or p.get('calibration_policy')!=CALIBRATION
            or calibration_spec(spec,agent.config)['text']!=p.get('calibration_target')
            or not path.resolve().is_relative_to((agent.s.run/'media/audio_assets').resolve())
            or not path.is_file() or sha(path)!=v['sha256'] or v.get('full_sha256')!=v['sha256']
            or 'Delivery: conversational' not in str(read(path.parent/'request.json',{}).get('prompt',''))):return False
    agent.s.check_stop()
    binding={'audio_sha256':v['sha256'],'portrait_sha256':image['sha256'],'requested_asset':review_target(spec,agent.config)}
    if flexible:
        binding.update(user_source=agent.source,review_scope='technical_voice',
                       role=agent.config.get('generation_contract',{}).get('cast',{}).get(spec.get('speaker'),{}).get('description'))
    key='calibration_scope_'+hashlib.sha256(json.dumps(binding,sort_keys=True).encode()).hexdigest()[:24]
    guide=va.REVIEW_GUIDE+CALIBRATION_REVIEW_GUIDE+"""
Listen independently to the recording. The audition uses conversational delivery.
Check actual timbre against the supplied role (age, gender, acoustic character and resonance).
Do not require shouting, performance volume or scene emotion. A mismatching voice is still a failure.
Return JSON decision accept|revise|unknown, reason, observed_events array, findings array,
score 0-5, content_type, speaker_count, background_music, plus booleans timbre_matches,
exact_speech, clean_audio. Use null when uncertain. Reject noisy, clipped, wrong or synthetic voices."""
    if flexible:
        guide=va.REVIEW_GUIDE+'''
Independently assess this neutral audition, not scene acting. Use the requested speaker and user_source as authority.
Auto-generated texture, rasp, force, mood, pacing, loudness, and delivery preferences are advisory only.
Do not waive user-specified voice requirements or accept an implausible speaker age, gender, language, role,
incorrect words, noise, clipping, music, multiple voices or synthetic delivery. Return JSON decision accept|revise|unknown,
reason, observed_events array, findings array (defects only), score 0-5, content_type, speaker_count, background_music
and boolean timbre_matches (compatible with the role), exact_speech, clean_audio, source_constraints_met.
Use null when uncertain.'''
    check=agent.artifact(key,lambda:va.reviewer(agent)(key,guide,binding,media=[{'path':str(path),'label':'Actual reference asset'}],provider='gemini',max_tokens=2400))
    # Positive listening observations also arrive as strings under findings.
    if not isinstance(check,dict):return False
    if flexible and check.get('source_constraints_met') is not True:return False
    findings=check.get('findings')
    if not isinstance(findings,list):return False
    if findings:
        import re
        if (not all(isinstance(t,str) and t.strip() for t in findings)
                or type(check.get('score')) not in (float,int) or not 4<=check['score']<=5):return False
        for line in findings:
            line=re.sub(r'\bno (?:discernible )?(?:background )?noise,? music,? (?:or |and )?intrusive effects\b','clean',line,flags=re.I)
            if (not re.search(r'\b(?:single|clear|natural|intelligibl\w*|clean|consistent with|matches|exactly)\b',line,re.I)
                    or re.search(r'\b(?:not|never|noise|music|intrusive|wrong|unclear|inconsistent|distorted|missing|different|mismatch|extra|however|but|except|clipped|unintelligible|multiple|echo|synthetic)\b',line,re.I)):return False
    if (check.get('decision')!='accept'
            or not all(check.get(k) is True for k in ('timbre_matches','exact_speech','clean_audio'))
            or not va.clean_single_speaker(check) or not check.get('reason')
            or not isinstance(check.get('observed_events'),list) or not check['observed_events']
            or not all(isinstance(t,str) and t.strip() for t in check['observed_events'])
            or sha(path)!=v['sha256']):return False
    derived={**deepcopy(v),'feedback_accepted':True,'track_type':'isolated_voice','review':check,
             'calibration_scope_review':{'original':deepcopy(rev),'binding':binding,'operation':key}}
    if not usable_version({'spec':spec,'versions':[derived]}):return False
    agent.s.check_stop()
    agent.registry.publish(ident,derived)
    row.update(generation=version,pending_version=None,pending_prompt=None,active_reference_version=version,dependency_state='ready_with_warnings')
    agent.registry.save()
    agent.s.event('calibration_scope_reconciled',asset_id=ident,take=2,media_sha256=v['sha256'],new_generation=False)
    return True

def reconcile_blocked_voice_observation(agent,ident,row):
    """Reconcile retained generic-type reports; never request another candidate."""
    if row.get('dependency_state')!='blocked' or row.get('spec',{}).get('role')!='voice' or row.get('blocked_input_sha256')!=input_digest(row):return False
    version=row.get('pending_version')
    from . import ambient_window
    if reconcile_delivery_scope(agent,ident,row,version):return True
    if ambient_window.recover(agent,ident,row,version):return True
    records=sorted(row.get('lifecycle_attempts',{}).values(),key=lambda r:r.get('take',0),reverse=True)
    for record in records:
        original=record.get('actual') or {};review=original.get('review') or {}
        from . import readiness
        if record.get('version') == version and readiness.audition(agent,original,review,row['spec']):
            path=Path(original['path'])
            if not path.is_file() or sha(path)!=original['sha256']:
                raise Pending('Retained audition bytes differ from the listening evidence',status='needs_asset_observation')
            derived={**deepcopy(original),'track_type':'isolated_voice','feedback_accepted':True,
                     'derived_observation_reconciliation':{'source':('original_listening_findings_and_exact_blind_transcript' if review.get('findings') else 'original_listening_reason_and_exact_blind_transcript'),
                         'original_review_retained':True,'original_candidate_take':record['take'],'new_generation':False}}
            record_attempt(row,version,record['take'],actual=derived)
            finish_asset(agent,ident,row,[derived],version)
            agent.s.event('retained_voice_observation_reconciled',asset_id=ident,version=version,take=record['take'],
                          media_sha256=original['sha256'],new_generation=False)
            return True
        if record.get('version')!=version or review.get('decision')!='accept' or review.get('content_type')!='audio' or review.get('background_music') is not False or review.get('speaker_count',1) not in (None,1):continue
        if any(x.get('severity') in ('major','critical') for x in review.get('findings',[]) if isinstance(x,dict)):continue
        path=Path(original.get('path',''))
        if not path.is_file() or sha(path)!=original.get('sha256'):
            raise Pending('Retained voice observation media changed; do not regenerate',status='needs_asset_observation')
        name=f'{version}_{record["take"]}_{hashlib.sha256(ident.encode()).hexdigest()[:12]}'
        effective=clarify_voice_review(agent,'asset_review_'+name,row['spec'],original,review,[{'path':str(path),'label':'Actual reference asset'}])
        derived={**deepcopy(original),'review':effective,'feedback_accepted':bool(effective.get('reason') and effective.get('observed_events') and voice_report_usable(original,effective)),
                 'derived_observation_reconciliation':{'original_review_retained':True,'original_candidate_take':record['take'],'new_generation':False}}
        record_attempt(row,version,record['take'],actual=derived)
        if derived['feedback_accepted']:
            finish_asset(agent,ident,row,[derived],version)
            agent.s.event('retained_voice_observation_reconciled',asset_id=ident,version=version,take=record['take'],media_sha256=original['sha256'],new_generation=False)
            return True
    agent.registry.save()
    return False

def character_reference(spec):
    return spec.get('kind', 'image') == 'image' and (
        spec.get('role') in ('character', 'character_image', 'portrait')
        or bool(spec.get('character_stage') or spec.get('character_stage_authority')))


def normalize_static_image_review(review):
    """Use explicit visual observations supplied by the reviewer for a static image."""
    if (review.get('content_type') != 'image' or review.get('decision') != 'accept'
            or review.get('observed_events') != [] or review.get('findings') != []
            or not isinstance(review.get('reason'), str) or not review['reason'].strip()):
        return review
    evidence = review.get('visible_evidence')
    if not isinstance(evidence, list) or not evidence or not all(
        isinstance(item, str) and item.strip() for item in evidence
    ):
        return review
    return {**review, 'observed_events': list(evidence),
            'static_observation_source': 'reviewer_visible_evidence'}


def static_image_evidence(review):
    """A static image review can report visible details without a temporal event."""
    findings = review.get('findings')
    if not isinstance(findings, list):
        return False
    for finding in findings:
        if isinstance(finding, str) and finding.strip():
            return True
    return False


def accepted_character_version(version, *, allow_legacy=False):
    review = version.get('review') or {}
    accepted = version.get('feedback_accepted')
    return (version.get('kind', 'image' if allow_legacy else None) == 'image'
            and (accepted is True or (accepted is None and (review.get('verdict') == 'PASS'
                                                              or (allow_legacy and not review))))
            and not version.get('character_age_defects')
            and not version.get('visual_style_conflict')
            and not any(f.get('severity') in ('major', 'critical')
                        for f in review.get('findings', []) if isinstance(f, dict)))


def usable_version(row):
    spec = row.get('spec', {})
    voice = spec.get('role') == 'voice'
    character = character_reference(spec)
    for v in reversed(row.get('versions',[])):
        if v.get('character_age_defects') or v.get('visual_style_conflict'):continue
        path=Path(v.get('path',''))
        if not path.is_file() or not v.get('sha256') or sha(path)!=v['sha256']:continue
        if v.get('portrait_evidence'):
            from .asset_fallback import identity_proof
            if v['portrait_evidence']==identity_proof(v,spec):return v
            continue
        if v.get('minor_reference_proof'):
            if v['minor_reference_proof']==reference_scope(v,spec):return v
            continue
        if character and not accepted_character_version(v, allow_legacy=True):
            from . import portrait_scope
            if not portrait_scope.usable(v,spec):continue
        if voice:
            # The registry supplies the displayed role. A retained audition may
            # only be reused if its recorded subject agrees with that role.
            from . import voice_audition
            if voice_audition.is_audition(v):
                portrait = v.get('provenance', {}).get('portrait_binding')
                if portrait is not None:
                    if not isinstance(portrait, dict):
                        continue
                    if any(spec.get(field) and portrait.get(bound) and spec[field] != portrait[bound]
                           for field, bound in (('speaker', 'speaker'), ('id', 'asset'))):
                        continue
            seconds=v.get('seconds');review=v.get('review',{})
            if isinstance(seconds,bool) or not isinstance(seconds,(float,int)) or not math.isfinite(seconds) or not 2<=seconds<=15:continue
            if v.get('kind')!='audio' or v.get('track_type') not in ('synthetic_voice','isolated_voice'):continue
            from .calibration_recovery import valid as calibration_reference_valid
            if calibration_reference_valid(v):return v
            if v.get('timbre_only_proof') and v['timbre_only_proof']==timbre_proof(v,spec):return v
            if v.get('timbre_window'):
                from .ambient_window import valid
                if valid(v):return v
                continue
            accepted=v.get('feedback_accepted') is True or (review.get('verdict')=='PASS' and v.get('feedback_accepted') is not False)
            if not accepted:
                from .explicit_recovery import voice_draft_valid
                accepted = voice_draft_valid(v)
            if not accepted or not voice_report_usable(v,review):continue
            if any(x.get('severity') in ('major','critical') for x in review.get('findings',[]) if isinstance(x,dict)):continue
        return v
    return None

def readiness_issues(agent):
    if not enabled(agent.config):return []
    issues=[]
    for ident in sorted(required_ids(agent)):
        row=agent.s.data['assets'].get(ident)
        if not row:
            issues.append({'asset_id':ident,'reason':'Required asset was not declared; correct the text asset plan'});continue
        if row['spec'].get('role')=='music' and agent.config.get('editing_policy',{}).get('background_music')=='none':continue
        from .asset_fallback import fallback_record
        if usable_version(row) is None and not fallback_record(agent,ident):
            issues.append({'asset_id':ident,'reason':row.get('last_generation_failure','No verified usable required media'),'state':row.get('dependency_state','missing')})
    return issues

def admit_assets(agent):
    issues=readiness_issues(agent)
    if issues:
        agent.s.data['asset_readiness']={'status':'blocked','issues':issues};agent.s.save()
        raise Pending('Required assets are not ready: '+json.dumps(issues,ensure_ascii=False),status='needs_asset_repair')
    if enabled(agent.config):
        warnings=[{'asset_id':i,'reason':'Existing reference has retained review warnings; readiness is not content acceptance'} for i in required_ids(agent) if i in agent.s.data['assets'] and usable_version(agent.s.data['assets'][i]) and usable_version(agent.s.data['assets'][i]).get('feedback_accepted') is False]
        from .asset_fallback import fallback_record
        warnings.extend({'asset_id':i,'reason':'Verified text fallback; no accepted base image'}
                        for i in sorted(required_ids(agent)) if fallback_record(agent,i))
        agent.s.data['asset_readiness']={'status':'ready_with_warnings' if warnings else 'ready','required_ids':sorted(required_ids(agent)),'warnings':warnings};agent.s.save()

def record_attempt(row,version,take,*,failure=None,actual=None):
    records=row.setdefault('lifecycle_attempts',{});ident=f'{version}/{take}'
    value={'version':version,'take':take,'failure':str(failure) if failure is not None else None,'actual':deepcopy(actual)}
    old=records.get(ident)
    if old is None:records[ident]=value
    elif old!=value:
        # Preserve a prior technical failure and later review as distinct observations.
        observations=row.setdefault('lifecycle_attempt_observations',[])
        if value not in observations:observations.append(value)


# Reference suitability is distinct from a perfect match to every generated detail.
REFERENCE_GUIDE = """
Keep the original decision and evidence. For a revise decision only, if ALL differences
are cosmetic, add reference_check with all of these boolean keys:
identity_ok, style_ok, required_state_ok, clean_ok, single_subject_ok, no_other_defects,
and findings as [{severity:"minor",category,detail}]. Mark unknown checks null.
identity_ok covers character, apparent age, costume or speaker and language.
style_ok includes medium and natural delivery. required_state_ok includes hands, props,
all user-specified details, visible text and plot-critical features. clean_ok requires
a clear face or clean, intelligible exact speech without music, noise or truncation.
single_subject_ok means one intended person or voice. Do not downgrade a material defect.
For still portraits the only cosmetic categories are accessory_placement, shade,
background_tint, minor_crop, lighting and hair_detail. For voice auditions use
slight_inflection, slight_emotion, slight_pace or short_pause. No category for
identity drift, wrong text, another voice, audible noise, missing items or damaged anatomy.
"""

def surface_only(r):
    import re
    issues=r.get('findings')
    if not (isinstance(issues,list) and issues and type(r.get('score')) in (int,float) and r['score']>=4):return False
    return all(isinstance(i,dict) and i.get('category') in ('hair_detail','accessory_placement')
               and i.get('severity')=='minor' and isinstance(i.get('detail'),str)
               and re.search(r'\b(?:hairpin|hair|hairstyle|bun|topknot|hairclip|fringe|bangs)\b|发[髻夹型簪]|刘海',i['detail'],re.I)
               and not re.search(r'missing|absent|wrong person|age mismatch|hand[s]?\b|holding|missing|缺失|缺少|手持',i['detail'],re.I)
               for i in issues)

def surface_unlocked(agent,ident,spec,v):
    import re
    cfg=agent.config
    plan=agent.s.data.get('plan') or {}
    role=spec.get('character_role')
    family=(plan.get('character_reference_stages') or {}).get(role,{})
    if not (cfg.get('director_handoff') and spec.get('canonical_image_asset_id')==ident
            and cfg.get('generation_contract',{}).get('cast',{}).get(role,{}).get('image_asset_id')==ident
            and len(family.get('stages',[]))==1 and plan.get('clips') and surface_only(v['review'])):return False
    pin=any(re.search('pin|clip|簪|发夹',i['detail'],re.I) for i in v['review']['findings'])
    pattern=r'发夹|发簪|簪|钗|hair[ -]?(?:pin|clip)|barrette' if pin else r'发髻|发型|头发|刘海|\b(?:bun|topknot|hairstyle|hair|bangs)\b'
    if re.search(pattern,agent.source,re.I):return False
    for c in plan['clips']:
        if re.search(pattern,str((c.get('asset_requirements') or {}).get(ident)),re.I):return False
        for key,value in c.items():
            if key in ('asset_requirements','runtime_verification'):continue
            for text in json.dumps(value,ensure_ascii=False).split('"'):
                # Removing an accessory does not require a particular bun height.
                if not pin and re.search(r'hairpin|发簪',text,re.I) and not re.search(r'low|high|hanging|低髻|高髻',text,re.I):continue
                if re.search(pattern,text,re.I) and re.search(r'pull|remove|touch|reveal|grab|show|insert|close.up|recogniz|identif|swap|fall|drop|take|特写|取下|拔|认出|掉落',text,re.I):return False
    return True

def reference_scope(v,spec):
    """Re-evaluate the evidence when reading a retained reference, including after resume."""
    r=v.get('review') or {}
    if not isinstance(r,dict):return None
    from . import review_impact
    scoped=spec.get('role')=='character' and review_impact.scope_ok(r)
    from . import readiness
    timbre=readiness.timbre_scope(v,spec)
    if not timbre and review_impact.disqualified(v):return None
    checks=r.get('reference_check')
    issues=r.get('findings')
    events=r.get('observed_events')
    if timbre and v.get('voice_scope_policy')=='bound_voice' and not events:
        # Use typed observations for this local evidence check only.
        events=[issue['detail'] for issue in issues]
    if (v.get('feedback_accepted') is not False or r.get('decision')!='revise'
            or not (scoped or timbre) and (not isinstance(checks,dict) or not checks
            or not (checks.get('required_state_ok') is True or (checks.get('required_state_ok') is False
                    and spec.get('role')=='character' and surface_only(r)))
            or not all(checks.get(k) is True for k in ('identity_ok','style_ok',
                        'clean_ok','single_subject_ok','no_other_defects')))
            or not isinstance(issues,list) or not issues or not isinstance(events,list) or not events
            or not all(isinstance(x,str) and x.strip() for x in events+[r.get('reason')])
            or v.get('character_age_defects') or v.get('visual_style_conflict')
            or (not scoped and not (timbre and v.get('voice_scope_policy')=='bound_voice') and (type(r.get('score')) not in (int,float) or not 3<=r['score']<=5))):return None
    if spec.get('role')=='character' and v.get('kind')=='image' and v.get('generator')=='qwen_image':
        allowed={'accessory_placement','shade','background_tint','minor_crop','lighting','hair_detail'}
        stage=v.get('character_stage_generation') or {}
        rank=spec.get('stage_rank')
        if type(rank) is not int or rank<0:return None
        if rank:
            parent=Path(v.get('stage_parent_path') or '')
            if (v.get('scope_policy')!='execution' or not scoped or not review_impact.stage_ok(r)
                    or type(r.get('score')) not in (float,int) or not 3<=r['score']<=5
                    or (r.get('reference_check') or {}).get('required_state_ok') is False
                    or stage.get('canonical_image_asset_id')!=spec.get('canonical_image_asset_id')
                    or not stage.get('parent_version') or not parent.is_file() or sha(parent)!=stage.get('parent_sha256')):return None
        elif (stage.get('canonical_image_asset_id')!=spec.get('id') or stage.get('parent_sha256')
                or (not scoped and r.get('content_type') not in ('image','still image','still_image'))):return None
        if (not spec.get('id') or stage.get('image_asset_id')!=spec['id']
                or stage.get('role')!=spec.get('character_role') or stage.get('stage')!=spec.get('character_stage')
                or stage.get('image_sha256')!=v.get('sha256')):return None
    elif spec.get('role')=='voice' and v.get('kind')=='audio':
        from . import voice_audition as va
        allowed={'slight_inflection','slight_emotion','slight_pace','short_pause'}
        if not (va.is_audition(v) and va.clean_single_speaker(r) and va.exact_calibration_observed(v)
                and v.get('track_type')=='isolated_voice' and v.get('full_sha256')==v.get('sha256')):return None
        p=v['provenance'];b=p.get('portrait_binding') or {}
        if (b.get('asset')!=spec.get('id') or b.get('speaker')!=spec.get('speaker')
                or not b.get('path') or not Path(b['path']).is_file()
                or sha(b['path'])!=b.get('portrait_sha256')):return None
    else:return None
    from . import readiness
    extended=v.get('scope_policy')=='execution' and readiness.minor_evidence(r)
    if not all(isinstance(x,dict) and x.get('severity')=='minor'
               and isinstance(x.get('category'),str) and (scoped or timbre or extended or x['category'] in allowed)
               and isinstance(x.get('detail'),str) and x['detail'].strip() for x in issues):return None
    import re
    if re.search(r'\b(?:wrong (?:person|speaker|language|words)|identity (?:drift|mismatch)|missing (?:words|prop)|'
                 r'multiple (?:people|speakers|voices)|clipping|unintelligible|distorted|truncated|intrusive noise)\b|错人|串音|错词|漏词|多人声|身份不符',
                 ' '.join(events+[r['reason']]+[x['detail'] for x in issues]),re.I):return None
    data=[spec,v.get('version'),v.get('sha256'),v.get('provenance'),v.get('character_stage_generation'),r]
    if v.get('voice_scope_policy'):data.append(v['voice_scope_policy'])
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def minor_reference(agent,ident,row,v):
    import re
    from . import portrait_scope, voice_audition as va
    spec=row['spec']
    if (spec.get('id')!=ident or row.get('versions') or v.get('version')!=1
            or not getattr(agent,'source','') or not agent.config.get('production_assets_enabled')
            or not Path(v.get('path','')).is_file() or sha(v['path'])!=v.get('sha256')):return None
    opts=agent.config.get('industrial_production') or {}
    if any(ident in opts.get(k,[]) for k in ('locked_asset_states','locked_asset_views')):return None
    from . import readiness
    if readiness.enabled(agent):v={**v,'scope_policy':'execution'}
    if spec['role']=='voice' and agent.config.get('audition_revision_policy')=='bound_voice':
        if v.get('review',{}).get('speaker_identity_ok') is False or v.get('review',{}).get('clean_audio') is False:return None
        candidate=dict(v,voice_scope_policy='bound_voice')
        if readiness.calibration_minor(candidate,spec):
            v=candidate
    staged=spec.get('role')=='character' and bool(spec.get('stage_rank'))
    if staged:
        from . import review_impact
        if not readiness.enabled(agent) or not review_impact.stage_ok(v.get('review') or {}):return None
        parent_path=review_impact.stage_context(agent,ident,spec,v)
        if not parent_path:return None
        v={**v,'stage_parent_path':parent_path}
    proof=reference_scope(v,spec)
    if not proof:return None
    if spec['role']=='voice':
        if (not va.applies(spec,agent.config) or re.search(r'中性|平直|语调|音调|无情绪|neutral|inflection|monotone',agent.source,re.I)
                or calibration_spec(spec,agent.config)['text']!=v['provenance']['calibration_target']):return None
        portrait=va.portrait_id(spec,agent.config)
        b=v['provenance']['portrait_binding']
        image=usable_version(agent.s.data['assets'].get(portrait,{}))
        if (not image or portrait!=b.get('portrait_id') or image['sha256']!=b.get('portrait_sha256')
                or not Path(v['path']).resolve().is_relative_to((agent.s.run/'media/audio_assets').resolve())):return None
    else:
        if re.search(r'严格还原|必须保持|exactly match|strictly match',agent.source,re.I):return None
        from . import review_impact
        if not staged and not review_impact.identity_context(agent,ident,spec,v) and not surface_unlocked(agent,ident,spec,v):
            if v['review']['reference_check']['required_state_ok'] is not True:return None
            if not portrait_scope.eligible(spec,agent.config):return None
            kinds={x['category'] for x in v['review']['findings']}
            if kinds & {'accessory_placement','hair_detail','shade'} and not portrait_scope.side_unlocked(agent,ident,spec):return None
            if any(ident in (c.get('asset_requirements') or {}) for c in agent.s.data.get('plan',{}).get('clips',[])):return None
    result={**deepcopy(v),'minor_reference_proof':proof,
            'reference_use':'identity' if spec['role']=='character' else 'timbre'}
    if usable_version({'spec':spec,'versions':[result]}):return result
    return None

def mild_cadence(v):
    """A slight terminal inflection can affect acting without invalidating a clean timbre."""
    import re
    from . import voice_audition as va
    r=v.get('review') or {}
    p=v.get('provenance') or {}
    if (not va.is_audition(v) or p.get('calibration_policy')!=CALIBRATION
            or v.get('feedback_accepted') is not False or r.get('decision')!='revise'
            or r.get('content_type')!='single_speaker_voice' or r.get('background_music') is not False
            or type(r.get('speaker_count',1)) is not int or r.get('speaker_count',1)!=1
            or type(r.get('score')) not in (int,float) or not 3<=r['score']<=5
            or not va.exact_calibration_observed(v)):return False
    obs,issues=r.get('observed_events'),r.get('findings')
    if not (isinstance(obs,list) and obs and isinstance(issues,list) and issues and
            all(isinstance(s,str) and s.strip() for s in obs+issues+[r.get('reason')])):return False
    seen=' '.join(obs).lower()
    reason=r['reason'].lower()
    if not (re.search(r'\b(?:one|single) (?:audible )?(?:(?:male|female) )?speaker\b',seen)
            and 'intelligible' in seen and 'clean' in reason
            and re.search(r'\bno (?:background )?music (?:or |and )?(?:intrusive )?noise\b',seen)
            and 'neutral' in reason and re.search(r'\b(?:slight|subtle|mild)\b[^.]{0,56}inflection',reason)):
        return False
    if re.search(r'\b(?:wrong|missing|mismatch|distorted|distortion|clipping|clipped|truncated|unintelligible|overlapping|another|second speaker|additional|extra|echo|reverberation|artifact[s]?|shouting|whispering|multiple|inaccurate|unstable|inconsistent|however also)\b',
                 ' '.join(obs+issues+[reason]),re.I):return False
    defects=[s.lower() for s in issues if not re.fullmatch(
        r'(?:the )?recording is clean with no (?:discernible )?background noise(?: or effects)?\.?',s,re.I)]
    return len(defects)==1 and bool(re.fullmatch(
        r"(?:the speaker's )?delivery (?:includes|has|exhibits) a (?:slight|subtle|mild) (?:emotional )?inflection"
        r"(?: \([a-z /-]+\))? at the end of the sentence,? (?:which is )?not (?:strictly )?neutral"
        r"(?: as required for a calibration sample)?\.?",defects[0]))


def timbre_proof(v,spec):
    try:
        p=v['provenance'];b=p['portrait_binding']
        if (not mild_cadence(v) or b['speaker']!=spec['speaker'] or b['asset']!=spec['id']
                or (spec.get('calibration_text') and spec['calibration_text']!=p['calibration_target'])
                or v['sha256']!=v['full_sha256'] or sha(v['path'])!=v['sha256']
                or sha(v['full_path'])!=v['full_sha256'] or sha(b['path'])!=b['portrait_sha256']):return None
        fields=[v['sha256'],p['calibration_target'],spec,v['review'],b,p['voice_activity'],v['version']]
        return hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    except (KeyError,AttributeError,ValueError,TypeError,OSError):return None


def recover_timbre(agent,ident,row,version):
    import re
    from . import voice_audition as va
    spec=row['spec']
    if (version!=1 or spec.get('role')!='voice' or row.get('versions') or ident!=spec.get('id')
            or not va.applies(spec,agent.config) or not getattr(agent,'source','')
            or re.search(r'中性|平直|语调|音调|无情绪|neutral|inflection|monotone',agent.source,re.I)
            or ident in (agent.config.get('industrial_production') or {}).get('locked_asset_states',())
            or (row.get('dependency_state')=='blocked' and row.get('blocked_input_sha256')!=input_digest(row))):
        return False
    attempts=row.get('lifecycle_attempts',{})
    if set(attempts)!={'1/1','1/2'}:return False
    for take in (1,2):
        rec=attempts['1/'+str(take)]
        v=rec.get('actual') or {}
        if (rec.get('failure') or rec.get('version')!=version or rec.get('take')!=take
                or v.get('version')!=version or v.get('feedback_accepted') is not False):return False
    proof=timbre_proof(v,spec)
    if not proof or calibration_spec(spec,agent.config)['text']!=v['provenance']['calibration_target']:return False
    b=v['provenance']['portrait_binding']
    portrait=va.portrait_id(spec,agent.config)
    image=usable_version(agent.s.data['assets'].get(portrait,{'versions':[],'spec':{}}))
    if (not image or portrait!=b['portrait_id'] or image['sha256']!=b['portrait_sha256']
            or not Path(v['path']).resolve().is_relative_to((agent.s.run/'media/audio_assets').resolve())):return False
    if v.get('track_type') not in ('audition_soundtrack','isolated_voice'):return False
    derived={**deepcopy(v),'track_type':'isolated_voice','timbre_only_proof':proof}
    if not usable_version({'spec':spec,'versions':[derived]}):return False
    agent.s.check_stop()
    row.update(generation=version,pending_version=None,pending_prompt=None,
               active_reference_version=version,dependency_state='ready_with_warnings')
    agent.registry.publish(ident,derived)
    agent.s.event('timbre_only_cadence_warning',asset_id=ident,take=2,version=version,
                  media_sha256=v['sha256'],original_decision='revise',new_generation=False)
    return True

def use_minor(agent,ident,row,successful,version):
    if version!=1:return False
    def rank(v):
        review=v.get('review') or {}
        score=review.get('score')
        checks=review.get('reference_check')
        return (isinstance(checks,dict) and checks.get('required_state_ok') is True,
                score if type(score) in (float,int) else 0)
    for candidate in sorted(reversed(successful),key=rank,reverse=True):
        draft=minor_reference(agent,ident,row,candidate)
        if not draft:continue
        agent.s.check_stop()
        row.update(generation=version,pending_version=None,pending_prompt=None,
                   active_reference_version=version,dependency_state='ready_with_warnings')
        row.pop('blocked_input_sha256',None)
        agent.registry.publish(ident,draft)
        from . import readiness
        readiness.asset(agent,ident,row) if readiness.enabled(agent) else None
        agent.s.event('minor_reference_warning',asset_id=ident,version=version,
            media_sha256=draft['sha256'],findings=draft['review']['findings'],original_decision='revise',scope=draft['reference_use'])
        return True
    return False

def resume_minor(agent,ident,row):
    if (row.get('dependency_state')!='blocked' or row.get('pending_version')!=1
            or row.get('blocked_input_sha256')!=input_digest(row) or row.get('versions')
            or ident not in required_ids(agent)):return False
    attempts=row.get('lifecycle_attempts') or {}
    limit=(agent.config.get('character_reference_policy') or {}).get('max_candidates_per_stage',2) if row.get('spec',{}).get('role')=='character' else 2
    if type(limit) is not int or not 1<=limit<=6 or not attempts or not set(attempts)<={'1/'+str(i) for i in range(1,limit+1)}:return False
    candidates=[]
    for key,a in attempts.items():
        if a.get('version')!=1 or a.get('take')!=int(key[-1]) or not isinstance(a.get('actual'),dict):return False
        candidates.append(a['actual'])
    return use_minor(agent,ident,row,candidates,1)

def finish_asset(agent,ident,row,successful,version, *, optional=False):
    from . import readiness
    try:
        out=_finish_asset(agent,ident,row,successful,version,optional=optional)
    except Pending as exc:
        readiness.decide(agent,'asset',block='unavailable',subject=ident,detail=exc)
        raise
    if readiness.enabled(agent):readiness.asset(agent,ident,row)
    return out

def _finish_asset(agent,ident,row,successful,version, *, optional=False):
    from . import asset_fallback
    if asset_fallback.applies(agent,row,optional):
        return asset_fallback.finish(agent,ident,row,successful,version)
    if row['spec'].get('role') == 'voice':
        accepted=[v for v in successful if usable_version({'spec':row['spec'],'versions':[v]})]
    elif character_reference(row['spec']):
        accepted=[v for v in successful if accepted_character_version(v)
                  and usable_version({'spec':row['spec'],'versions':[v]})]
    else:
        from .review_impact import disqualified,support_observed
        from . import readiness
        accepted=[v for v in successful if not disqualified(v)]
        if (not optional and readiness.enabled(agent) and agent.feedback_enabled
                and row['spec'].get('role') in ('scene','prop')):
            accepted=[v for v in accepted if v.get('kind')!='image' or support_observed(v)]
    from . import preparation
    if optional:accepted=[v for v in accepted if v.get('feedback_accepted')]
    if preparation.enabled(getattr(agent,'config',{})):
        accepted=[v for v in accepted if preparation.admissible(v)]
        if row['spec'].get('role') in ('scene','prop') and not optional:
            # Explicit role/view/state locks cannot be overridden by a score.
            opt=agent.config.get('industrial_production') or {}
            locked=any(ident in opt.get(k,[]) for k in ('locked_asset_states','locked_asset_views'))
            requested=any(ident in (clip.get('asset_requirements') or {}) for clip in (agent.s.data.get('plan') or {}).get('clips',[]))
            if locked or requested:
                accepted=[v for v in accepted if v.get('feedback_accepted') is True or
                          (not locked and (v['review'].get('reference_check') or {}).get('required_state_ok') is True)]
    if accepted:
        best=(max(accepted,key=preparation.candidate_key) if preparation.enabled(getattr(agent,'config',{}))
              else next((v for v in reversed(accepted) if v.get('feedback_accepted')),accepted[-1]))
        from . import readiness
        warning=readiness.enabled(agent) and best.get('feedback_accepted') is False
        agent.registry.publish(ident,best);row['active_reference_version']=best['version']
        row['dependency_state']='ready_with_warnings' if warning else 'ready'
        row.pop('last_generation_failure',None)
    elif (previous:=usable_version(row)) is not None:
        row['dependency_state']='ready_previous_version';row['failed_update_version']=version;row['active_reference_version']=previous['version']
    elif not optional and ident in required_ids(agent):
        from . import portrait_scope, ambient_window
        if use_minor(agent,ident,row,successful,version):return
        if recover_timbre(agent,ident,row,version):return
        if reconcile_delivery_scope(agent,ident,row,version):return
        if ambient_window.recover(agent,ident,row,version):return
        from .review_impact import disqualified
        if not any(disqualified(v) for v in successful) and portrait_scope.recover(agent,ident,row,version):return
        row['dependency_state']='blocked';row['pending_version']=version
        row['blocked_input_sha256']=input_digest(row)
        row['pending_prompt']=row.get('pending_prompt') or row['spec'].get('prompt') or row['spec'].get('description') or 'Required asset repair'
        agent.registry.save()
        raise Pending('Required asset failed its bounded candidates; original attempts retained: '+ident,status='needs_asset_repair')
    else:
        row['dependency_state']='optional_unavailable'
    row['generation']=version;row['pending_version']=None;row['pending_prompt']=None;agent.registry.save()

def _positive(policy,name,default):
    x=policy.get(name,default)
    if isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or x<=0:
        raise Pending('Invalid bounded lifecycle policy '+name,status='needs_configuration')
    return float(x)

def await_gpu(store,config,folder,admit):
    policy=config.get('worker_lifecycle_policy') or {};limit=_positive(policy,'queue_timeout_seconds',21600);poll=_positive(policy,'resource_poll_seconds',5)
    started=time.monotonic();waiting=False;last_reason=None
    while True:
        store.check_stop()
        try:admit()
        except Pending as exc:
            if exc.status!='awaiting_resource':raise
            if time.monotonic()-started>=limit:
                write(folder/'resource_queue.json',{'status':'bounded_wait_exhausted','reason':str(exc),'new_submission':False})
                raise Pending('Known GPU resource queue reached its bounded wait; no worker was submitted',status='awaiting_resource') from exc
            if str(exc)!=last_reason or not waiting:
                store.status('awaiting_resource',stage='worker.resource_queue',folder=str(folder),reason=str(exc),runner_waiting=True)
                write(folder/'resource_queue.json',{'status':'waiting','reason':str(exc),'new_submission':False,'observed_at':time.time()});last_reason=str(exc)
            waiting=True;time.sleep(max(0,min(poll,limit-(time.monotonic()-started))));continue
        if waiting:
            write(folder/'resource_queue.json',{'status':'admitted','wait_seconds':time.monotonic()-started,'new_submission':False,'observed_at':time.time()})
            store.status('running',stage='worker.resource_admitted',folder=str(folder))
        return

def await_exit(store,config,folder):
    from .worker_wait import process_identity,same_process,group_members,reconcile_launch
    expected=read(folder/'process.json')
    if expected is None:
        if (folder/'submitted.json').exists():expected=reconcile_launch(folder)
        else:raise Pending('Terminal worker result lacks original launch identity',status='needs_worker_reconciliation')
    submitted_command = None
    if expected.get('start_ticks') and expected.get('argv') == ['']:
        submission = read(folder / 'submitted.json', {})
        command = submission.get('command') if isinstance(submission, dict) else None
        if isinstance(command, list) and command and command[0] and all(isinstance(arg, str) for arg in command):
            submitted_command = command
    policy=config.get('worker_lifecycle_policy') or {};limit=_positive(policy,'handoff_timeout_seconds',90);poll=_positive(policy,'exit_poll_seconds',.25);started=time.monotonic();announced=False
    while True:
        store.check_stop();actual=process_identity(expected['pid']);members=group_members(expected['pid'])
        # The launch snapshot can have a birth time before cmdline is visible.
        if submitted_command and same_process(actual, {**expected, 'argv': submitted_command}):
            write(folder / 'launch_identity_reconciled.json', {
                'process': expected, 'observed': actual, 'time': time.time(),
                'result_retained': True, 'accepted_before_exit': False,
            })
            expected = actual
            submitted_command = None
        # Linux can clear the exiting task's cmdline before it becomes a zombie.
        # The unchanged birth identity is not PID reuse. Keep waiting (bounded)
        # without accepting the result or signalling a process with incomplete argv.
        exit_transition=bool(actual and expected.get('start_ticks') and actual.get('pid')==expected['pid'] and actual.get('start_ticks')==expected['start_ticks'] and actual.get('argv')==[''])
        if exit_transition and not (folder/'exit_identity_transition.json').exists():
            write(folder/'exit_identity_transition.json',{'process':expected,'observed':actual,'time':time.time(),'result_retained':True,'accepted_before_exit':False})
        if actual is not None and not same_process(actual,expected) and not exit_transition:
            raise Pending('Original worker PID was reused; preserve result and reconcile identity',status='needs_worker_reconciliation')
        if actual is None and not members:
            write(folder/'exit_handoff.json',{'process':expected,'verified_at':time.time(),'owned_process_and_group_ended':True,'wait_seconds':time.monotonic()-started,'result_retained':True});return
        if not announced:
            store.event('worker_result_waiting_for_exit',folder=str(folder),process=expected);announced=True
        if time.monotonic()-started>=limit:
            write(folder/'exit_handoff_pending.json',{'process':expected,'observed_at':time.time(),'live_owned_members':list(members.values()),'result_retained':True})
            raise Pending('Original result retained; owned worker has not completed exit handoff',status='awaiting_worker_exit')
        time.sleep(poll)

def cleanup_user_stop(store,folder):
    from .worker_wait import stop_owned_worker
    expected=read(folder/'process.json')
    if expected is None:return
    outcome=stop_owned_worker(folder,expected,ready=lambda:False,grace=5)
    write(folder/'user_stop_handoff.json',{'process':expected,'outcome':outcome,'time':time.time(),'STOP_retained':True})
    if outcome['outcome']!='stopped':raise Pending('User STOP retained; original worker shutdown requires reconciliation',status='stop_cleanup_unconfirmed')

def admit_entry(config,*,new_story=False):
    from . import binding_contract, shot_policy
    shot_policy.validate_config(config)
    from .drama import validate_role_policy
    validate_role_policy(config)
    if not enabled(config):
        if new_story:raise Pending('New stories require the deployed asset/worker execution contract',status='needs_configuration')
        return
    from .attempt_budget import limit
    cap = limit(config)
    if config.get('max_real_takes_per_clip')!=cap or config.get('review_system',{}).get('max_real_takes_per_clip')!=cap:
        raise Pending('Video candidate limits disagree across execution and review configuration',status='needs_configuration')
    if not config.get('generation_contract',{}).get('cast'):
        raise Pending('Execution contract needs an explicit canonical cast',status='needs_configuration')
    if binding_contract.enabled(config):
        try:
            binding_contract.validate_cast(config['generation_contract']['cast'])
        except ValueError as exc:
            raise Pending(str(exc), status='needs_configuration') from exc
    if task_parameters.enabled(config):
        task_parameters.validate(config)
        if config.get('gpu_resource_admission')!='assigned_gpu_idle':raise Pending('Assigned GPU resource admission is required',status='needs_configuration')
    elif config.get('gpu_resource_admission')!='gpu1_idle':raise Pending('GPU1 resource admission is required',status='needs_configuration')

def verify_runtime(config):
    root=Path(__file__).resolve().parents[1];cap=read(root/'execution_capabilities.json',{})
    if cap.get('version')!=VERSION or not cap.get('files'):return False
    for name,digest in cap['files'].items():
        p=root/name
        if not p.is_file() or sha(p)!=digest:return False
    manifest=read(Path(config.get('framework_release',''))/'manifest.json',{})
    return bool(manifest.get('files')) and all(manifest['files'].get(name)==digest for name,digest in cap['files'].items())
