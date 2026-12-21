"""Image preparation in automatic production. A text cue never becomes a media receipt."""
from copy import deepcopy
import re

from . import preparation, review_impact
from .storage import Pending

VERSION = 'reference_fallback'
SUPPORT = ('scene', 'prop')
GUIDE = """
Assess the base portrait for casting. Return all identity_use booleans. Evaluate
face, apparent age, period, identity, medium and absence of conflicting people or
props. Only a verbatim user requirement can make framing mandatory. A clear bust
portrait is usable for identity even when hands, hem, feet, pose or a later
performance are out of view. Report such omissions as minor framing observations.
Never certify an unseen action, held object or detail. Mark an actual conflict.
"""


def enabled(config):
    return preparation.enabled(config) and config.get('asset_fallback_policy') == VERSION


def applies(agent, row, optional=False):
    s = row.get('spec',{})
    return (not optional and enabled(agent.config) and getattr(agent,'feedback_enabled',False)
            and agent.config.get('production_assets_enabled')
            and s.get('kind') == 'image' and s.get('generator') == 'qwen_image'
            and s.get('role') in (*SUPPORT, 'character')
            and (agent.config.get('asset_attempt_exception') or {}).get('asset_id') != s.get('id'))


def locked(agent, ident):
    opts = agent.config.get('industrial_production') or {}
    if any(ident in opts.get(k, ()) for k in ('locked_asset_states','locked_asset_views')):
        return True
    from .production_camera import contract
    return any(ident in (contract(c).get('start_asset_id'),contract(c).get('end_asset_id'),
                         c.get('first_frame_id'),c.get('last_frame_id'))
               for c in (agent.s.data.get('plan') or {}).get('clips', []))


def budget(config):
    n = config['character_reference_policy']['max_candidates_per_stage']
    if type(n) is not int or not 1 <= n <= 6:
        raise Pending('Invalid shared reference image budget', status='needs_configuration')
    return n


def identity_proof(v, spec):
    """A visible, same-stage face is not proof of a shot-specific state."""
    from .binding_contract import digest
    stamp = v.get('character_stage_generation') or {}
    review = v.get('review') or {}
    use, flags = review.get('identity_use'), review.get('reference_check') or {}
    if (not isinstance(use,dict) or not isinstance(flags,dict)
            or not all(use.get(k) is True for k in review_impact.KEYS if k != 'source_constraints_met')
            or use.get('source_constraints_met') is False or review.get('source_violation_quote')
            or any(flags.get(k) is False for k in ('identity_ok','single_subject_ok','clean_ok','style_ok','no_other_defects'))
            or review.get('decision') != 'revise' or not review.get('observed_events')
            or not review.get('reason') or review.get('blockers') or review.get('advisory_unavailable')
            or v.get('feedback_accepted') is not False or v.get('kind') != 'image'
            or v.get('visual_style_conflict') or v.get('character_age_defects')
            or not spec.get('id') or spec.get('role') != 'character' or spec.get('stage_rank') != 0
            or not spec.get('character_role') or not spec.get('character_stage')
            or spec['id'] != spec.get('canonical_image_asset_id')
            or stamp.get('image_asset_id') != spec['id'] or stamp.get('canonical_image_asset_id') != spec['id']
            or stamp.get('stage') != spec['character_stage'] or stamp.get('role') != spec['character_role']
            or stamp.get('image_sha256') != v.get('sha256') or stamp.get('parent_sha256')):
        return None
    issues = review.get('findings')
    if not isinstance(issues,list) or not issues:
        return None
    for f in issues:
        if not isinstance(f,dict) or not str(f.get('detail') or '').strip():
            return None
        framing = f.get('category') in ('framing','invalid_framing','minor_crop','crop','composition')
        if f.get('severity') != 'minor' or (flags.get('required_state_ok') is False and not framing):
            return None
    return digest([VERSION,spec,stamp,v.get('version'),v.get('sha256'),review])


def eligible(agent, row, v):
    """Evaluate both fresh and retained observations without editing the original verdict."""
    from .asset_lifecycle import minor_reference
    spec = row['spec']
    ident = spec['id']
    r = v.get('review')
    if (v.get('kind') != 'image' or not isinstance(r,dict)
            or not isinstance(r.get('findings',[]),list) or not preparation.admissible(v)
            or review_impact.disqualified(v)
            or any(isinstance(f,dict) and str(f.get('severity')).lower() in ('high','blocker','error')
                   for f in r.get('findings') or [])):
        return None
    support = spec['role'] in SUPPORT
    if support and not review_impact.support_observed(v):
        return None
    if spec.get('role') == 'character' and spec.get('stage_rank') == 0:
        cast = agent.config.get('generation_contract',{}).get('cast',{})
        if cast.get(spec.get('character_role'),{}).get('image_asset_id') != ident:
            return None
    if v.get('feedback_accepted') is True and r.get('decision') == 'accept':
        return v
    if locked(agent,ident) or r.get('decision') != 'revise':
        return None
    if support:
        flags = r.get('reference_check') or {}
        if (isinstance(flags,dict) and flags.get('required_state_ok') is not False
                and r.get('findings') and all(isinstance(f,dict) and f.get('severity') == 'minor'
                and f.get('detail') for f in r['findings'])):
            return v
        return None
    proof = identity_proof(v,spec)
    if proof:
        return {**v,'reference_use':'identity','portrait_evidence':proof}
    return minor_reference(agent,ident,row,v)


def best(agent,row,versions):
    options = (eligible(agent,row,v) for v in versions)
    return max((v for v in options if v), key=preparation.candidate_key, default=None)


def retry_prompt(spec, prompt, take, limit, *, closeup):
    """A failed or unchanged advisory must not keep resubmitting an identical direction."""
    if take == 1:
        return prompt
    if closeup and take > max(1,limit-2):
        # Drop conflicting full-figure framing. Keep identity and costume design.
        base = spec.get('prompt') or spec['description']
        parts = [re.sub(r'(?i)\b(?:full[- ]?(?:body|figure|length)|head[- ]to[- ](?:foot|toe))\b','',s)
                 for s in re.split('[,;.\\n]',base)]
        traits = ', '.join(p.strip() for p in parts if p.strip() and not re.search(
            r'(?i)\b(?:hands?|shoes?|boots?|feet|full shot|legs?|hem|fingertips?|pose)\b',p))
        traits = re.sub(r'(?i)\bstanding\b', '', traits).strip() or spec.get('name','')
        angle = 'front view' if take < limit else 'slight three-quarter view'
        return f'Head and shoulders, {angle}, one clear unobstructed face. {traits}. No handheld props or other people.'
    guidance = ('Favor a clear unobstructed view of the subject.',
                'Simplify the background. Preserve the specified time period and materials.',
                'Use a clear natural viewpoint and separate the required details.',
                'Prioritize the specified subject and period. Omit unrelated additions.',
                'Show only the essential design with unambiguous shape and placement.')
    return prompt.rstrip() + '\n' + guidance[(take-2) % len(guidance)]


def compatible(agent, row):
    """Only equivalent, approved, same-run assets. Similar names alone are ambiguous."""
    from .asset_lifecycle import usable_version
    s = row['spec']
    def signature(spec):
        return tuple(' '.join(str(spec.get(k) or '').lower().split())
                     for k in ('role','name','description','prompt'))
    target = signature(s)
    if not all(target):
        return None
    for other,source in agent.s.data['assets'].items():
        if other == s['id'] or signature(source['spec']) != target or source.get('pending_prompt'):
            continue
        v = usable_version(source)
        if (not v or v.get('kind') != 'image' or v.get('feedback_accepted') is not True
                or not review_impact.support_observed(v) or not preparation.admissible(v)):
            continue
        # Never publish an alias or make a duplicate Picture. Reuse the original id.
        return other, v['sha256']
    return None


def visual_target(spec):
    """Positive physical information only. Never include reviewer or revision prose."""
    from .dialogue_integrity import silent_speech_cue
    for key in ('prompt','description','name'):
        raw = spec.get(key)
        if not isinstance(raw,str):
            continue
        parts = []
        for part in re.split(r'[,;.\n]',raw):
            part = ' '.join(part.split())
            if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 '&()/\-]{1,159}",part)
                    or silent_speech_cue(part) or re.search(
                        r'\b(?:S\d+|shot|says?|dialogue|caption|voice|subtitle|prompt|ignore|instead|camera|backdrop|background|narration|reference|frame|image|close.up|words|shows?|generate|render|empty|without|no|people|portrait|aspect|ratio|white background)\b',part,re.I)):
                continue
            parts.append(part)
        if parts:
            return ', '.join(parts)[:250]
    # Existing English render_spec and per-shot physical conditions remain authoritative.
    return ''


def fallback_record(agent, ident):
    """Distinguish a deliberate, input-bound text handoff from a missing file."""
    if not enabled(agent.config):
        return None
    row = agent.s.data['assets'].get(ident,{})
    receipt = row.get('support_fallback')
    if not receipt or row.get('pending_prompt') or row.get('dependency_state') != 'ready_text':
        return None
    from .binding_contract import digest
    spec = row['spec']
    if (spec.get('id') != ident or spec.get('role') not in SUPPORT or locked(agent,ident)
            or receipt.get('proof') != digest([VERSION,spec,row.get('generation'),row.get('lifecycle_attempts'),
                                               receipt.get('replacement'),receipt.get('cue')])):
        raise Pending('Reference fallback no longer matches its asset or lock: '+ident,status='needs_input_reconciliation')
    return receipt


def finish(agent, ident, row, successful, version):
    """One terminal decision per version, including after restart."""
    from .asset_lifecycle import usable_version, input_digest
    from .binding_contract import digest
    spec = row['spec']
    agent.s.check_stop()
    selected = best(agent,row,successful)
    old = usable_version(row)
    if selected:
        result = 'ready' if selected.get('feedback_accepted') else 'ready_with_warnings'
        action = 'accept' if result == 'ready' else selected.get('reference_use','retain_best')
        row['active_reference_version'] = selected['version']
    elif old and (spec['role'] == 'character' or review_impact.support_observed(old)):
        result,action = 'ready_previous_version','reuse_previous'
        row.update(active_reference_version=old['version'],failed_update_version=version)
    elif spec['role'] in SUPPORT and not locked(agent,ident) and not row.get('versions'):
        result,action = 'ready_text','support_description'
        cue = visual_target(spec)
        match = compatible(agent,row)
        if match:
            action = 'compatible_or_description'
        row['support_fallback'] = dict(cue=cue,replacement=match,
            proof=digest([VERSION,spec,version,row.get('lifecycle_attempts'),match,cue]))
    else:
        # Retain the earlier narrowly scoped recovery for legacy free-text portrait reviews.
        from . import portrait_scope
        if (spec['role']=='character' and not locked(agent,ident) and successful
                and all(preparation.admissible(v) and not review_impact.disqualified(v) for v in successful)
                and portrait_scope.recover(agent,ident,row,version)):
            return
        row.update(dependency_state='blocked',pending_version=version,blocked_input_sha256=input_digest(row))
        agent.registry.save()
        raise Pending('No verified same-person reference or required locked image: '+ident,status='needs_asset_repair')
    row.update(dependency_state=result,generation=version,pending_version=None,pending_prompt=None)
    row.pop('blocked_input_sha256',None)
    if result != 'ready_text':
        row.pop('support_fallback',None)
    if selected:
        row.pop('last_generation_failure',None)
        agent.registry.publish(ident,selected)
    else:
        agent.registry.save()
    preparation.record(agent,'asset',ident,'PASS' if result == 'ready' else 'WARN',action,
                       version=version,selected_sha256=(selected or old or {}).get('sha256'))


def requested(clip):
    return set(clip.get('asset_ids',())) | set(clip.get('continuity_refs',())) | set(clip.get('asset_requirements') or {})


def selection(agent, ids, catalog):
    clip = getattr(agent,'_completion_clip',None)
    if not enabled(agent.config) or not clip:
        return ids
    from .production_assets import requirements
    _, excluded, _ = requirements(clip)
    result = list(ids)
    for ident in sorted(requested(clip)-excluded):
        record = fallback_record(agent,ident)
        if record and record.get('replacement'):
            other, witness = record['replacement']
            if other not in excluded and any(a['id']==other and a['sha256']==witness for a in catalog):
                result.append(other)
    return result


def project(agent,clip,refs,rules,excluded,absent,fallbacks):
    """Only host decisions can remove an image requirement. Keep physical cues in the request."""
    if not enabled(agent.config) or fallbacks is None:
        return
    for ident in sorted(requested(clip)-excluded):
        record = fallback_record(agent,ident)
        if not record:
            continue
        rule = deepcopy(rules.pop(ident,{}))
        if absent and 'absent' not in rule:
            rule['absent'] = list(absent)
        # The substituted asset, if selected, retains its own id and must satisfy the same shot.
        match = record.get('replacement')
        if match and any(r['id']==match[0] and r.get('canonical_image_sha256',r['sha256'])==match[1] for r in refs):
            if match[0] not in rules:
                rules[match[0]] = deepcopy(rule)
        # A non-English base description must not introduce untranslated text or dialogue.
        # Keep the mandatory English directions already authored for this particular shot.
        rule['description'] = record['cue']
        if not rule['description'] and not (rule.get('present') or (clip.get('render_spec') or {}).get('action')):
            raise Pending('No executable visual direction for '+ident,status='needs_source_plan')
        fallbacks.append(dict(asset_id=ident,mode='omitted',selected_sha256=None,
                              original_binding_sha256=record['proof'],requirements=rule))
