"""Judge whether evidence supports the requested use, separate from artistic quality."""
from __future__ import annotations
from .storage import Pending

SCRIPT = """
Return production_impact as an extra JSON field {level:"advisory"|"blocking", evidence:[...]}.
Evaluate executability separately from your editorial verdict. A blocking issue must
identify the scene, concrete conflicting facts and why no faithful filming is possible
(e.g. contradictory mandatory events, missing required outcome, impossible timing,
unregistered speaking identity or changed locked text). Missing polish, preferred
staging, emphasis, mood, transition or pacing refinements are advisory. Do not invent
requirements from your own suggested alternatives. Keep the original review and issues.
Approximate percentages, cut preferences and inferred presentation details are
never hard constraints. For a blocking judgement quote exact user requirements
and identify concrete scene numbers, or give the inescapable physical contradiction.
Only use an explicit user mandate, never an inferred preference, as a source lock.
"""
PORTRAIT = """
Evaluate this image as a canonical IDENTITY reference, not a shot or final frame.
Also supply identity_use with boolean fields recognizable, correct_role_and_age,
correct_medium, single_person, unobstructed_face, intact_anatomy, safe_state,
source_constraints_met. safe_state excludes foreign held objects, wrong mandatory
costume/state or misleading action. Only verbatim user_source is authoritative for source_constraints_met.
The generated character sheet, appearance, model prompt, proposed costume details,
pose, framing, and role brief are NOT user_source. Do not assume a detail is
mandatory because an automated description calls it required. A canonical portrait
is not proof of a later action or shot-specific close-up. Those are checked at binding.
If source_constraints_met is false, provide source_violation_quote as the exact
contiguous user_source passage demanding that missing feature. Otherwise use null.
Always preserve conflicts of medium, role, age, anatomy, identities and state.
Judge visibility outside the face separately. A missed framing or design preference
is minor when irrelevant to identity and not locked. Report observed evidence and
every deviation as a structured finding with severity, category and detail. Never
classify identity drift or an unusable face as a cosmetic preference.
"""
KEYS=('recognizable','correct_role_and_age','correct_medium','single_person',
      'unobstructed_face','intact_anatomy','safe_state','source_constraints_met')

def major(r):
    findings=r.get('findings')
    if not isinstance(findings,list):return False
    return any(isinstance(f,dict) and str(f.get('severity','')).lower() in
               ('critical','major','fatal','blocking','severe') for f in findings)

def script_level(r):
    impact=r.get('production_impact')
    if major(r) or r.get('blockers') or any(isinstance(i,dict) and i.get('severity') in ('major','critical','blocking') for i in (r.get('issues') or [])):return 'blocking'
    if isinstance(impact,dict) and impact.get('level') in ('blocking','advisory'):
        return impact['level']
    # Explicit minor-only reviews need no second opinion. Unstructured
    # objections and missing evidence still go to independent adjudication.
    issues=r.get('issues')
    if (not impact and issues and isinstance(issues,list) and not r.get('required_fixes')
        and not r.get('advisory_unavailable') and not r.get('findings')
        and all(isinstance(i,dict) and i.get('severity')=='minor' for i in issues)):
        return 'advisory'
    if r.get('verdict')=='PASS':return 'advisory'
    return 'unknown'

def gate_script(agent,draft,review,validate,*,recover=None):
    """Only arbitrate unclassified terminal editorial failures. Never modify the screenplay."""
    from . import readiness
    if readiness.enabled(agent):
        if readiness.script(agent,draft,review,validate)!='BLOCK':return draft
    else:validate(draft)
    result=review
    if script_level(review)!='advisory' and not major(review) and not review.get('blockers') and not any(isinstance(i,dict) and i.get('severity') in ('major','critical','blocking') for i in (review.get('issues') or [])):
        from .binding_contract import digest
        from . import production_board
        payload=dict(source=agent.source,screenplay=production_board.review_clock(agent,draft),review=review)
        clock_rule=''
        if payload['screenplay'] is not draft:
            payload['board_clock']=[]
            for i,scene in enumerate(payload['screenplay']['scenes'],1):
                read_s=sum(production_board.line_seconds(x) for x in scene['dialogue'])
                payload['board_clock'].append(dict(scene=i,seconds=scene['seconds'],read_s=round(read_s,3),
                    remaining_s=round(scene['seconds']-read_s,3)))
            clock_rule=(' The board_clock contains the actual director frame allocations. Prior review time estimates '
                        'may be obsolete. Recalculate timing findings with board_clock only, cite actual seconds and '
                        'remaining_s. Preserve source, identity, locked speech and real capacity blockers.')
        sig=digest(payload)[:18]
        result=agent.artifact('script_impact_'+sig,lambda:agent.advisory(
            'screenplay/impact_'+sig,'Assess only the reported conflicts against the supplied source and screenplay. Do not rewrite.'+SCRIPT+clock_rule+' Return ONLY production_impact with level and up to 4 concise evidence strings of at most 100 characters each. Do not repeat the review or source.',
            payload,max_tokens=4096))
    level=script_level(result)
    if result is not review and not isinstance(result.get('production_impact'),dict):level='unknown'
    if level=='unknown' and script_level(review)=='blocking':
        agent.s.warning('screenplay/impact','Inconclusive arbitration. Retaining original blocking evidence.')
        result,level=review,'blocking'
    agent.s.event('script_impact',level=level,review_verdict=review.get('verdict'),
                  impact=result.get('production_impact'),issues=review.get('issues'))
    if level=='blocking' and recover is not None:
        # One corrective pass at most. No recursion on unknown, malformed or transport failures.
        fixed,checked=recover(result)
        if not isinstance(checked,dict) or checked.get('verdict') not in ('PASS','FAIL') or checked.get('advisory_unavailable'):
            raise Pending('Source correction could not be verified.',status='needs_source_plan')
        gate_script(agent,fixed,checked,validate)
        return fixed
    if level!='advisory':
        raise Pending('Unresolved blocking or unverified screenplay constraint. See script_impact.',status='needs_source_plan')
    readiness.decide(agent,'script',warn='arbitrated_advisory',detail=result.get('production_impact'))
    agent.s.warning('screenplay/review','Advisory only. Original editorial findings retained.')
    return draft

def scope_ok(r):
    """Independent of suggested categories. Complete affirmative evidence is mandatory."""
    use=r.get('identity_use')
    if not isinstance(use,dict) or not all(use.get(k) is True for k in KEYS):return False
    flags=r.get('reference_check') or {}
    if not isinstance(flags,dict) or any(flags.get(k) is False for k in
            ('identity_ok','style_ok','single_subject_ok','clean_ok','no_other_defects')):return False
    findings=r.get('findings')
    return bool(isinstance(findings,list) and findings and all(isinstance(x,dict)
        and x.get('severity')=='minor' and isinstance(x.get('detail'),str) and x['detail'].strip()
        and isinstance(x.get('category'),str) and x['category'].strip() for x in findings))

def identity_context(agent,ident,spec,v):
    cfg=agent.config
    if not (cfg.get('director_handoff') and cfg.get('production_assets_enabled')
        and spec.get('canonical_image_asset_id')==ident and spec.get('stage_rank')==0
        and cfg.get('generation_contract',{}).get('cast',{}).get(spec.get('character_role'),{}).get('image_asset_id')==ident):
        return False
    opts=cfg.get('industrial_production') or {}
    if any(ident in opts.get(k,[]) for k in ('locked_asset_states','locked_asset_views')):return False
    return scope_ok(v['review'])

def disqualified(v):
    r=v.get('review') or {}
    checks=r.get('identity_use') or {}
    flags=r.get('reference_check') or {}
    return bool(major(r) or (isinstance(flags,dict) and any(flags.get(k) is False for k in
                ('identity_ok','style_ok','single_subject_ok','clean_ok')))
                or (isinstance(checks,dict) and any(checks.get(k) is False for k in KEYS))
                or v.get('visual_style_conflict') or v.get('character_age_defects'))

def clarify_identity(agent,ident,spec,v):
    """One separate read of the actual asset, only for an inconclusive rejection."""
    from .storage import sha
    from .binding_contract import digest
    from pathlib import Path
    r=v.get('review') or {}
    use=r.get('identity_use') or {}
    # Inferred design details cannot create user locks. An ungrounded veto
    # requires an independent source-only reading, never an automatic pass.
    ungrounded=False
    if isinstance(use,dict) and use.get('source_constraints_met') is False:
        quote=r.get('source_violation_quote')
        if isinstance(quote,str) and quote.strip() and quote.strip() in agent.source:return r
        check={**r,'identity_use':{**use,'source_constraints_met':True}}
        ungrounded=not disqualified({**v,'review':check})
    if (r.get('decision')!='revise' or (disqualified(v) and not ungrounded) or scope_ok(r)
            or spec.get('stage_rank')!=0 or v.get('kind')!='image'
            or not Path(v['path']).is_file() or sha(v['path'])!=v.get('sha256')):return r
    agent.s.check_stop()
    proof=dict(user_source=agent.source,requested=spec,original=r,image_sha256=v['sha256'])
    if ungrounded:
        proof=dict(user_source=agent.source,role=spec.get('character_role'),
                   reported_differences=r.get('findings'),image_sha256=v['sha256'],
                   scope='Distinguish a literal user mandate from a proposed design. Do not infer the source from the report.')
    token=digest(proof)[:20]
    prompt=PORTRAIT+"""
Reinspect the supplied pixels. This is a use-specific audit. Return decision revise,
score 1..5, content_type still_image, reason, observed_events as strings, identity_use,
and structured findings. Do not erase a serious defect or infer an occluded face.
List major and critical conflicts explicitly. A minor design preference does not
need to be fulfilled by the identity reference. The actual shot has separate checks."""
    audit=agent.artifact('identity_scope_'+token,lambda:agent.advisory(
        'asset/'+ident+'/identity_scope_'+token,prompt,proof,provider='doubao',
        media=[{'path':v['path'],'label':'Actual portrait'}],max_tokens=2000))
    if not scope_ok(audit) or major(audit) or audit.get('decision')!='revise':return r
    if ungrounded and audit.get('source_violation_quote'):return r
    flags=r.get('reference_check') or {}
    if not isinstance(flags,dict) or any(flags.get(k) is False for k in
            ('identity_ok','style_ok','single_subject_ok','clean_ok','no_other_defects')):return r
    return {**audit,'original_review':r,'source_digest':token}

STAGED_PORTRAIT = PORTRAIT + """
The first image is a stage-specific identity reference. The second is the
canonical face. Verify the same person across the two images and the requested
life stage, costume class, required props and physical state on the FIRST image.
Also return stage_use with booleans same_person, correct_stage, correct_costume,
correct_props. Unverified facts cannot be true. A missing required costume change
is serious. A nonessential belt ornament or expression is a minor finding unless
explicitly locked or necessary to identify the stage.
"""


def stage_ok(review):
    fields=review.get('stage_use')
    return (isinstance(fields,dict) and all(fields.get(k) is True for k in
            ('same_person','correct_stage','correct_costume','correct_props')))


def stage_context(agent,ident,spec,v):
    from .asset_lifecycle import usable_version
    role=spec.get('character_role')
    base=spec.get('canonical_image_asset_id')
    family=(agent.s.data['plan'].get('character_reference_stages') or {}).get(role,{})
    if not base or base==ident or family.get('canonical_image_asset_id')!=base:return None
    if not any((x.get('id'),x.get('image_asset_id'),x.get('rank'))==
               (spec.get('character_stage'),ident,spec['stage_rank']) for x in family.get('stages',[])):return None
    if agent.config.get('generation_contract',{}).get('cast',{}).get(role,{}).get('image_asset_id')!=base:return None
    parent=usable_version(agent.s.data['assets'].get(base,{}))
    stamp=v.get('character_stage_generation') or {}
    if not parent or parent.get('kind')!='image' or not parent.get('version'):return None
    if (stamp.get('parent_sha256'),stamp.get('parent_version'))!=(parent['sha256'],parent['version']):return None
    return parent['path']


SUPPORT_REVIEW = """
For a prop or scene, distinguish incidental design variations from wrong objects,
wrong medium, unusable images, or violations of required plot state or user locks.
Return structured findings with severity, category and detail, and required_state_ok
as a boolean inside reference_check. Only a material contradiction warrants false.
Do not treat styling suggestions as user requirements.
"""


def support_observed(v):
    """A retry suggestion may be usable. A missing observation is not an image review."""
    from .asset_lifecycle import static_image_evidence
    r=v.get('review')
    if not isinstance(r,dict) or r.get('advisory_unavailable') or disqualified(v):return False
    flags=r.get('reference_check') or {}
    if not isinstance(flags,dict) or flags.get('required_state_ok') is False:return False
    if r.get('decision') not in ('accept','revise') or not str(r.get('reason') or '').strip():return False
    events=r.get('observed_events')
    return bool((isinstance(events,list) and any(isinstance(x,str) and x.strip() for x in events))
                or static_image_evidence(r))
