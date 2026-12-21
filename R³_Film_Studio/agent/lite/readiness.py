"""Production admission. Raw reviews stay immutable. No dispatch or retry here."""
import re
from .storage import Pending

def enabled(agent):
    return getattr(agent,'config',{}).get('readiness_policy')=='execution'

def decide(agent,stage,*,block=None,warn=None,subject='',detail=''):
    level='BLOCK' if block else 'WARN' if warn else 'PASS'
    if enabled(agent):
        agent.s.event('readiness',stage=stage,level=level,subject=subject,
                      reason=block or warn or 'usable',detail=str(detail)[:400])
    return level

def editorial(review):
    if not isinstance(review,dict):return 'BLOCK'
    from .review_impact import script_level
    if script_level(review)=='blocking':return 'BLOCK'
    if review.get('required_fixes') or (review.get('timing_note') or {}).get('rewrite'):return 'BLOCK'
    return 'PASS' if review.get('verdict')=='PASS' and not any(review.get(k) for k in
        ('issues','findings','advisory_unavailable')) else 'WARN'

def script(agent,draft,review,validate):
    try:validate(draft)
    except (ValueError,Pending) as e:
        decide(agent,'script',block='invalid_structure',detail=e)
        raise
    level=editorial(review)
    return decide(agent,'script',block='source_or_timing' if level=='BLOCK' else None,
        warn='editorial' if level=='WARN' else None,detail=review.get('issues') if isinstance(review,dict) else '')

def direction(agent,text,lines,subject):
    """Use the sanitized field only when the remaining physical instruction is intact."""
    from .rhythm_board import check_physical,CUE
    from .dialogue_integrity import visual_only
    # Host timing is authoritative. Only remove redundant shot-length metadata.
    if isinstance(text,str) and not CUE.search(text) and not any(
            x.get('text') and x['text'] in text for x in lines):
        from .dialogue_integrity import TIMING
        short=TIMING.sub(lambda m:'' if re.search(r'\d|seconds?|secs?',m[0],re.I) else m[0],text)
        if short!=text:
            short=re.sub(r'\b(?:for|during|over|after|before)\s*(?=[.,;:]|$)','',short,flags=re.I)
            short=re.sub(r'\s+([.,;:])',r'\1',' '.join(short.split()))
            if len(re.findall(r'[A-Za-z]+',short))>=2:
                decide(agent,'board',warn='host_timing',subject=subject,detail=(text,short))
                text=short
    try:check_physical([text],lines)
    except ValueError as exc:
        if isinstance(text,str) and not CUE.search(text) and not any(
                l.get('text') and l['text'] in text for l in lines):
            clean,audit=visual_only({'action':text},silent=not lines)
            value=re.sub(r'\s+([.,;!?])',r'\1',clean['action']).strip()
            if (audit['trimmed_units'] and not audit['removed_units'] and not audit['fallback_fields']
                and all(x['reason']=='removed_independent_speech_or_duration_aside' for x in audit['trimmed_units'])
                and len(re.findall(r'[A-Za-z]+',value))>=2 and value!=text):
                check_physical([value],lines)
                decide(agent,'board',warn='redundant_aside',subject=subject,detail=(text,value))
                return value
        decide(agent,'board',block='unsafe_direction',subject=subject,detail=exc)
        raise
    return text

def asset(agent,ident,row):
    state=row.get('dependency_state')
    if state=='blocked':return decide(agent,'asset',block='required_unusable',subject=ident)
    if state in ('optional_unavailable','ready_previous_version','ready_with_warnings','ready_text'):
        return decide(agent,'asset',warn=state,subject=ident)
    versions=row.get('versions',[])
    v=next((v for v in reversed(versions) if v.get('version')==row.get('active_reference_version')),None)
    return decide(agent,'asset',subject=ident,warn='retained_findings' if
        v and (not v.get('feedback_accepted') or (v.get('review') or {}).get('findings')) else None)

def minor_evidence(review):
    """Unknown cosmetic tags are safe only given explicit affirmative evidence."""
    checks=review.get('reference_check')
    issues=review.get('findings')
    return (isinstance(checks,dict) and all(checks.get(k) is True for k in
        ('identity_ok','style_ok','clean_ok','single_subject_ok','required_state_ok','no_other_defects'))
        and isinstance(issues,list) and bool(issues) and all(isinstance(f,dict)
        and f.get('severity')=='minor' and isinstance(f.get('detail'),str) and f['detail'].strip()
        and isinstance(f.get('category'),str) and f['category'].strip()
        and not re.search(r'identity|wrong|speaker|transcript|language|missing|anatomy|damage|noise|clipp|multiple|mismatch|corrupt|unsafe',f['category'],re.I)
        for f in issues))

def normalize_stages(agent,row,families,subject):
    states=row.setdefault('character_states',{})
    if not isinstance(states,dict):raise ValueError('Expected character_states object')
    for role in set(row.get('visible_roles',[]))|set(states):
        family=families.get(role,[])
        options=family.get('stages',[]) if isinstance(family,dict) else family
        valid=[s['id'] for s in options]
        item=states.get(role,{})
        if not isinstance(item,dict):continue
        original=dict(item)
        keys=['stage','stage_id','character_stage','character_stage_id']
        values=[item.pop(k) for k in keys if k in item]
        matches=[s['id'] for s in options if s.get('image_asset_id') in row.get('asset_ids',[]) and s.get('image_asset_id')]
        if not values and len(valid)==1:values=valid
        if not values and len(matches)==1 and matches[0]!=valid[0]:values=matches
        if not values or any(v!=values[0] or v not in valid for v in values):
            decide(agent,'board',block='ambiguous_stage',subject=subject,detail=role)
            raise ValueError(f'character_states[{role}] requires exactly one stage from {valid}, use {{"stage":"<id>"}} for this visible role.')
        item['stage']=values[0]
        states[role]=item
        if original!=item:decide(agent,'board',warn='normalized_stage',subject=subject,detail=(role,values[0]))

COVERAGE="""
A visible actor binds one stage per card. If two forms of one identity coexist,
show them in separate successive cards using eyelines, matching actions and a shared
anchor prop. Preserve both forms, their interaction and the point of convergence.
Do not create a second speaker, add a suffix to a cast key, use secondary_stage
or an array of stages. Respect stage order for chronological roles. Use an insert
of the shared object for a simultaneous effect. Keep the exact line ledger.
Describe visible writing by the prop's registered name without quoting its text.
"""

def scene(agent,name,prompt,inputs,validate):
    from .storage import Unavailable
    try:
        return agent.models.json(name,prompt,inputs,max_tokens=13500,validate=validate)
    except Unavailable as exc:
        from . import preparation
        structural = (isinstance(exc,preparation.InvalidReply) if preparation.enabled(agent.config)
                      else str(exc).startswith('Three retained model-structure replies require attention: '+name+':'))
        if not enabled(agent) or not structural:
            raise
        decide(agent,'board',warn='bounded_reblocking',subject=name,detail=exc)
        diagnostic=str(exc)[:680]
    # Separate operation, one bounded call, no transport retries here. Fully revalidate.
    repair=prompt+COVERAGE+"""
Reblock this scene from the original screenplay and supplied registry. Prior coverage
was not executable. Keep every event, literal line ID, owner, required object and outcome.
Use compact physical directions with only the named actor, gesture and its visible result.
Avoid optional metadata and redundant camera prose. Resolve the supplied structural
failure. Never invent a role or alias. No secondary stage within a card."""
    return agent.models.json(name+'_reblock',repair,dict(inputs,structural_failure=diagnostic),
                             max_tokens=13500,validate=validate)

def audition(agent,actual,review,spec):
    from . import voice_audition as va
    from .storage import sha
    from pathlib import Path
    if not enabled(agent) or not va.is_audition(actual):
        return va.findings_supported_acceptance(actual,review)
    p=actual.get('provenance') or {}
    b=p.get('portrait_binding') or {}
    if (review.get('decision')!='accept' or not va.clean_single_speaker(review)
        or not va.exact_calibration_observed(actual) or not spec.get('speaker')
        or b.get('speaker')!=spec.get('speaker') or b.get('asset')!=spec.get('id')
        or (spec.get('calibration_text') and spec['calibration_text']!=p.get('calibration_target'))
        or not Path(actual.get('path','')).is_file() or sha(actual['path'])!=actual.get('sha256')
        or not Path(b.get('path','')).is_file() or sha(b['path'])!=b.get('portrait_sha256')):
        return False
    if agent.config.get('audition_revision_policy')=='bound_voice':
        if (review.get('intrusive_noise') or review.get('clean_audio') is False
                or review.get('speaker_identity_ok') is False or review.get('blockers')
                or review.get('advisory_unavailable')):
            return False
        # A positive finding can be a typed observation rather than a plain string.
        # Verify the bound waveform and transcript above. Never fabricate event data.
        findings=review.get('findings')
        if (not review.get('observed_events') and isinstance(findings,list) and findings
                and isinstance(review.get('reason'),str) and review['reason'].strip()
                and all(isinstance(item,str) and item.strip() or
                    isinstance(item,dict) and item.get('severity') in ('none','info','minor')
                    and isinstance(item.get('detail'),str) and item['detail'].strip()
                    for item in findings)):
            decide(agent,'asset',warn='structured_audio_plus_blind_asr',subject=spec['id'])
            return True
    if review.get('observed_events') or review.get('findings'):
        return va.findings_supported_acceptance(actual,review)
    if (review.get('observed_events')!=[] or review.get('findings')!=[]
        or type(review.get('score')) not in (int,float) or not 4<=review['score']<=5
        or not isinstance(review.get('reason'),str) or not review['reason'].strip()
        or review.get('intrusive_noise') is True or review.get('clean_audio') is False):
        return False
    decide(agent,'asset',warn='structured_audio_plus_blind_asr',subject=spec['id'])
    return True

def _visual_reveal(agent,clip,rows):
    """Do not expand an audio-only beat into camera action when a physical reveal exists.
    Retain line IDs, visibility, timing and cut order. Do not rewrite mixed action beats.
    """
    from .dialogue_integrity import visual_only,SPEECH,TIMING
    lines=clip.get('dialogue') or []
    def spoken(row):
        ids=row.get('speech_lines')
        if not isinstance(ids,list) or len(ids)!=1 or type(ids[0])!=int or not 1<=ids[0]<=len(lines):return False
        line=lines[ids[0]-1]
        return (row.get('visible_roles')==[line['speaker']] and
                (line.get('on_screen_or_offscreen') or 'on_screen')=='on_screen')
    for ix,row in enumerate(rows):
        if not ix:continue
        prev=rows[ix-1]
        raw=row.get('action');last=row.get('closing');reveal=row.get('reveal')
        if not all(isinstance(s,str) and s.strip() for s in (raw,last,reveal)):continue
        if raw.rstrip(' .')!=last.rstrip(' .') or not row.get('point_ids'):continue
        if (any(l.get('text') and l['text'] in raw+' '+reveal for l in lines)
            or SPEECH.search(reveal) or TIMING.search(reveal)
            or re.search(r'\b(?:talk\w*|speak\w*|says?|said|shout\w*|call\w*|mouth|voic\w*|whisper\w*|words?|line|reply|replies|asks?|speech|dialogue)\b',reveal,re.I)
            or not re.fullmatch(r"[A-Za-z][A-Za-z ',-]{5,200}\.?",reveal)):continue
        _,audit=visual_only({'action':reveal},silent=not row.get('speech_lines'))
        if audit['fallback_fields'] or audit['removed_units'] or audit['trimmed_units']:continue
        # In a spoken single, the physical reaction must belong to the same subject.
        actor=re.fullmatch(r"([A-Za-z][A-Za-z -]{0,50}?) (?:calls? out|shouts?|yells?|cries? out)(?: (?:for|to) [A-Za-z -]{1,48}?)?(?: at the top of (?:his|her|their) lungs)?\.?",raw,re.I)
        environment=(row.get('visible_roles')==[] and row.get('speech_lines')==[] and spoken(prev)
            and re.fullmatch(r"(?:his|her|their|the) (?:voice|shout|cry) (?:carries|echoes|travels|rings)(?: through| across| down| along) [A-Za-z -]+\.?",raw,re.I)
            and re.match(r"(?:an? |the )?(?:empty|unoccupied|deserted|vacant) ",reveal,re.I))
        if actor and spoken(row):
            if (not reveal.casefold().startswith(actor[1].casefold()+"'s ") or
                not re.search(r"\b(?:face|eyes|expression|brow|hands|jaw|fingers|gaze)\b",reveal,re.I)
                or re.search(r"\b(?:and|then|while|before|after|also|as|with)\b",raw,re.I)):continue
        elif environment:
            if not set(re.findall(r"[a-z]{5,}",raw.lower())) & set(re.findall(r"[a-z]{5,}",reveal.lower())):continue
        else:continue
        row['action']=row['closing']=reveal
        decide(agent,'coverage',warn='audio_beat_visualized_by_bound_reveal',subject=clip.get('id'),detail=(raw,reveal))
    for prev,row in zip(rows,rows[1:]):
        if not spoken(prev) or not isinstance(row.get('cut_on'),str):continue
        note=row['cut_on']
        physical=re.sub(r" after (?:shouting|speaking|(?:he|she|they) finish(?:es)? (?:shouting|speaking)|completing (?:his|her|their) (?:shout|line))\.?$","",note,flags=re.I)
        if physical==note or not re.search(r"\b(?:hands?|fingers?|jaw|gaze|eyes?|face|head|brow)\b",physical,re.I):continue
        _,audit=visual_only({'action':physical})
        if not any(audit[k] for k in ('removed_units','fallback_fields','trimmed_units')):
            row['cut_on']=physical
            decide(agent,'coverage',warn='physical_cut_without_delivery_aside',subject=clip.get('id'),detail=(note,physical))

def physical_close(agent,clip,rows):
    """A verbal summary cannot be a closing frame. Keep the same setup's witnessed action."""
    from .dialogue_integrity import visual_only,photograph_only,SPEECH
    if not enabled(agent) or not clip.get('director_beats'):return
    _visual_reveal(agent,clip,rows)
    lines=clip.get('dialogue',[])
    for row in rows:
        end=row.get('closing');act=row.get('action')
        ids=row.get('speech_lines')
        if not (isinstance(end,str) and isinstance(act,str) and ids and lines
                and all(type(i)==int and 1<=i<=len(lines) for i in ids)
                and SPEECH.search(end) and act.rstrip(' .').endswith(end.rstrip(' .'))
                and not any(line['text'] in act for line in lines)):continue
        prefix=act.rstrip(' .')[:-len(end.rstrip(' .'))].strip()
        if not prefix.endswith(('.',';','!','?')):continue
        actor=next((name for role,name in (clip.get('screen_names') or {}).items()
                    if role in row.get('visible_roles',[]) and role in {lines[i-1]['speaker'] for i in ids}
                    and end.startswith(name+' ') and name in prefix),None)
        if not actor:continue
        clean,audit=visual_only({'action':photograph_only(prefix)})
        if audit['removed_units'] or audit['fallback_fields'] or actor not in clean['action']:continue
        row['action']=row['closing']=clean['action']
        decide(agent,'coverage',warn='visual_endpoint_from_same_setup',subject=clip.get('id'),detail=end)

def reaction_fit(agent,clip,rows):
    """Fold an unvoiced final reaction into the preceding shared view only if necessary."""
    from . import clip_structure as cs
    if not enabled(agent) or len(rows)<3 or not clip.get('_performance_budget') or any(
        clip.get(k) for k in ('dialogue_timeline','camera_contract','completion_split')):return rows
    prev,end=rows[-2:]
    if end.get('speech_lines')!=[] or not prev.get('speech_lines') or not (
            set(end['visible_roles'])<=set(prev['visible_roles'])):return rows
    def frames(rs):
        return sum(n for _,n in cs.speech_layout(rs,clip['dialogue'],performance=clip['_performance_budget']))
    budget=round(clip['seconds']*24)
    if frames(rows)<=budget:return rows
    merged=dict(prev,action=prev['action'].rstrip('. ')+'. '+end['action'],closing=end['closing'],
                camera='Shared medium two-shot. Keep both faces and the final reaction clear.' if len(prev['visible_roles'])==2 else prev['camera'])
    result=rows[:-2]+[merged]
    if frames(result)>budget:return rows
    decide(agent,'coverage',warn='reaction_in_shared_frame',subject=clip.get('id'))
    return result

def calibration_minor(v,spec):
    """Voice-specific evidence when visual reference_check fields are absent."""
    from . import voice_audition as va
    if spec.get('role')!='voice' or v.get('voice_scope_policy')!='bound_voice':return False
    r=v.get('review') or {}
    issues=r.get('findings')
    if not (r.get('decision')=='revise' and isinstance(issues,list) and issues
            and va.is_audition(v) and va.clean_single_speaker(r)
            and va.exact_calibration_observed(v) and not r.get('blockers')
            and not r.get('advisory_unavailable') and not r.get('intrusive_noise')
            and r.get('clean_audio') is not False and r.get('speaker_identity_ok') is not False):
        return False
    flags=r.get('reference_check',{})
    if not isinstance(flags,dict) or any(flags.get(k) is False for k in
        ('identity_ok','single_subject_ok','clean_ok','no_other_defects','required_state_ok')):return False
    allowed={'slight_inflection','slight_emotion','slight_pace','short_pause','delivery_style',
        'emotional_delivery','voice_delivery_style','performance_style','pace','emotion','emotional_expression',
        'prosody','intonation','speaking_rate','pitch_inflection','cadence','pause','inflection','语速','停顿','语调','情绪'}
    if not all(isinstance(f,dict) and f.get('severity')=='minor' and
        isinstance(f.get('category'),str) and f['category'].strip().lower() in allowed
        and isinstance(f.get('detail'),str) and f['detail'].strip() for f in issues):return False
    obs=r.get('observed_events',[])
    if not isinstance(obs,list) or not all(isinstance(s,str) for s in obs):return False
    if not obs and r.get('clean_audio') is not True:return False
    evidence=' '.join(obs+[str(r.get('reason',''))]+[f['detail'] for f in issues]).lower().replace('_',' ')
    if re.search(r'wrong (?:person|speaker|voice|text|words?|language)|different (?:speaker|voice)|extra (?:voice|words?)|multiple (?:voices|speakers)|second speaker|\b(?:distorted|unintelligible|truncated|clipped)\b|错人|串音|错词|多人声|失真|重叠人声|漏词',evidence):return False
    return r.get('clean_audio') is True or bool(re.search(r'\b(?:clean (?:voice|audio|recording|single)|no (?:environmental |background |intrusive )?noise|noise free)\b|无杂音|无噪声|音频干净',evidence))


def timbre_scope(v,spec):
    """Voice identity and cleanliness, never a portrait's pose or artwork style."""
    from . import voice_audition as va
    if spec.get('role')!='voice' or v.get('scope_policy')!='execution':return False
    if v.get('voice_scope_policy')=='bound_voice':return calibration_minor(v,spec)
    r=v.get('review') or {}
    flags=r.get('reference_check') or {}
    findings=r.get('findings')
    if not (isinstance(flags,dict) and isinstance(findings,list) and findings
        and all(isinstance(f,dict) and f.get('severity')=='minor' for f in findings)
        and all(flags.get(k) is True for k in ('identity_ok','clean_ok','single_subject_ok','no_other_defects'))
        and flags.get('required_state_ok') is not False and not r.get('intrusive_noise')
        and r.get('clean_audio') is not False and not r.get('blockers')
        and va.is_audition(v) and va.clean_single_speaker(r) and va.exact_calibration_observed(v)):return False
    return all(f.get('category') in ('slight_inflection','slight_emotion','slight_pace','short_pause',
        'delivery_style','emotional_delivery','voice_delivery_style','performance_style') for f in findings)


def revision_key(agent,history_key,take):
    # Idempotent within one attempt. Different failed candidates need different reviews.
    return history_key+('/revise_'+str(take) if enabled(agent) and take>1 else '/revise')


def image_attempt(agent,ident,row,version,take,v,parents):
    from .binding_contract import digest
    actual=digest(v['prompt'])
    previous=(row.get('lifecycle_attempts',{}).get(f'{version}/{take-1}',{}).get('actual') or {})
    agent.s.event('asset_attempt_evidence',asset_id=ident,version=version,take=take,
        prompt_sha256=actual,media_sha256=v.get('sha256'),
        parent_sha256=[p.get('sha256') for p in parents],
        prompt_changed=(actual!=digest(previous['prompt']) if previous.get('prompt') else None),
        decision=v['review'].get('decision'),accepted=v.get('feedback_accepted'))
