"""A canonical identity is not a full-body blocking plate."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from .storage import sha

GUIDE = """
For this neutral canonical identity portrait use requested_asset.description and the ORIGINAL
requested_asset.prompt as authority. The optional generation direction is not a second contract.
Do not reject an otherwise correct unobstructed identity for a thigh/waist crop or the angle
of empty hands unless explicitly required in the original brief. Check hair, apparent age,
costume, facial visibility, other people, held objects, anatomy and style. State all defects.
The shot stage separately checks framing and action. Do not relax explicit constraints.
"""


def eligible(spec, config):
    key = spec.get('id')
    cast = config.get('generation_contract', {}).get('cast', {})
    options = config.get('industrial_production') or {}
    if not (config.get('director_handoff') and spec.get('role') == 'character'
            and spec.get('generator') == 'qwen_image' and spec.get('kind') == 'image'
            and spec.get('stage_rank') == 0 and spec.get('character_stage')
            and key and key == spec.get('canonical_image_asset_id')
            and cast.get(spec.get('character_role'), {}).get('image_asset_id') == key
            and not any(key in options.get(k, []) for k in ('locked_asset_views', 'locked_asset_states'))):
        return False
    brief = ' '.join(str(x) for x in (spec.get('description'), spec.get('prompt'),
                                      cast[spec['character_role']].get('description')))
    return not re.search(r'full[- ]?(?:body|length|figure)|head[- ]to[- ](?:toe|feet)|\b(?:feet|foot|shoes?|boots?|legs?|trousers|pants|skirt|lower body|pose|palms?|at (?:her|his|their) sides?)\b|全身|脚|鞋|裤|裙|下垂|双臂|手势', brief, re.I)


def framing_only(v):
    """Legacy unstructured reviews must explicitly confirm an empty-handed solo portrait."""
    rev = v.get('review') or {}
    findings = rev.get('findings')
    events = rev.get('observed_events')
    if not (v.get('feedback_accepted') is False and v.get('kind') == 'image'
            and v.get('generator') == 'qwen_image' and not v.get('character_age_defects')
            and not v.get('visual_style_conflict') and rev.get('decision') == 'revise'
            and rev.get('content_type') in ('image','still image')
            and type(rev.get('score')) in (int,float) and 4 <= rev['score'] <= 5
            and isinstance(rev.get('reason'),str) and rev['reason']
            and isinstance(findings,list) and len(findings) == 2
            and isinstance(events,list) and events and all(isinstance(t,str) for t in findings+events)):
        return False
    positive, issue = (f.lower() for f in findings)
    if not (all(k in positive for k in ('appearance','hair','clothing','meet'))
            and re.search(r'not a full[- ]body shot|full[- ]body (?:shot|framing) (?:is )?(?:missing|not)',issue)
            and re.search(r'thigh|waist|lower body',issue)):
        return False
    seen = ' '.join(events).lower()
    text = ' '.join([seen,positive,issue,rev['reason']]).lower()
    if re.search(r'\b(?:wrong|different|mismatch|mismatched|inconsistent|incorrect|extra person|occluded|obscured|distorted|deformed|blurred|artifact|artifacts|older|younger|damaged|illegible|holding|holds|fails|failed|except)\b|(?:hair|face|head|hands?) (?:is |are )?(?:cut|cropped|missing|not)|(?:not|never) (?:fully )?(?:meet|match)',text):
        return False
    return (all(w in seen for w in ('hair','facing the camera','hands are empty','no other people'))
            and bool(re.search(r'no other people,? (?:or )?props|no props',seen)))


def styling_only(v,spec):
    """Strict fallback for a neutral identity after both portraits were reviewed.
    A level/length detail is never proof of the wardrobe or pose in a later shot.
    """
    rev=v.get('review') or {}
    if (v.get('kind')!='image' or v.get('feedback_accepted') is not False
        or v.get('character_age_defects') or v.get('visual_style_conflict')
        or rev.get('decision')!='revise' or rev.get('content_type')!='image'
        or type(rev.get('score')) not in (int,float) or not 3<=rev['score']<=5):
        return False
    issues=rev.get('findings')
    events=rev.get('observed_events')
    if not (isinstance(issues,list) and 1<=len(issues)<=2 and isinstance(events,list)
            and events and all(isinstance(w,str) and w.strip() for w in issues+events+[rev.get('reason')])):
        return False
    # Restrict compatibility to one established medium, with affirmative evidence.
    prompt=spec.get('prompt','').lower()
    seen=' '.join(events).lower()
    if not ('3d' in prompt and rev.get('observed_medium')=='3d' and '3d' in seen
            and 'front-facing' in seen and 'face' in seen and 'hair' in seen
            and 'both hands are empty' in seen and 'no other people' in seen
            and re.search(r'no (?:other people or )?(?:additional )?props',seen)
            and 'neutral background' in seen):
        return False
    age=re.findall(r'\b(\d{2})(?:[- ]years?[- ]old)',prompt)
    if len(age)!=1 or int(age[0])<18 or not re.search(r'\b'+age[0]+r'[- ]years?[- ]old',seen):
        return False
    text=seen+' '+rev['reason'].lower()
    if re.search(r'\b(?:different|wrong|younger|older|obscured|occluded|deformed|missing|'
                 r'blurred|distorted|extra|artifact|damage|holding|holds|inconsistent|mismatch)\b',text):
        return False
    allowed=[
        r'(?:hair )?bun (?:is )?(?:positioned )?high (?:on (?:the )?(?:crown|top of the head) )?'
        r'(?:rather than|instead of) (?:the )?(?:required )?low bun(?: at the nape of the neck)?',
        r'sleeves(?: of the [a-z]+ top)? are (?:three-quarter|3/4)(?: length)?(?: ending above the wrist)?,? '
        r'(?:not|rather than|instead of) (?:the )?(?:required )?full-length(?: narrow)? sleeves'
        r'(?: reaching the wrist)?(?: with unrolled cuffs)?'
    ]
    return all(any(re.fullmatch(p,x.strip().lower().rstrip('.')) for p in allowed) for x in issues)


def unlocked_style(agent, ident, spec):
    source=getattr(agent,'source',None)
    if not isinstance(source,str) or not source.strip():return False
    if re.search(r'发髻|低髻|高髻|袖|头发|发型|腕|必须|严格还原|\b(?:bun|sleeves?|hair|wrist|cuffs?|hairstyle)\b',source,re.I):
        return False
    # No mid-story change of appearance. Do not relax an explicit shot lock.
    for c in (agent.s.data.get('plan') or {}).get('clips',[]):
        rule=(c.get('asset_requirements') or {}).get(ident)
        if rule and re.search(r'髻|袖|\b(?:bun|sleeves?|wrist|cuffs?)\b',str(rule),re.I):
            return False
    return not any(ref.get('id')==ident for refs in agent.s.data.get('asset_usage',{}).values()
                   if isinstance(refs,list) for ref in refs if isinstance(ref,dict))




def shade_only(v,spec):
    """Allow minor accessory shade differences only for establishing an identity."""
    rev=v.get('review') or {}
    if (v.get('kind')!='image' or v.get('generator')!='qwen_image' or
        v.get('feedback_accepted') is not False or v.get('character_age_defects') or
        v.get('visual_style_conflict') or rev.get('decision')!='revise' or
        rev.get('observed_medium') not in (None,'2d') or
        type(rev.get('score')) not in (int,float) or not 4<=rev['score']<=5):return False
    errors,events=rev.get('findings'),rev.get('observed_events')
    if not (isinstance(errors,list) and len(errors)==1 and isinstance(events,list) and events
        and all(isinstance(x,str) and x.strip() for x in events+errors+[rev.get('reason')])):return False
    prompt=spec.get('prompt','').lower()
    seen=' '.join(events).lower()
    reason=rev['reason'].lower()
    age=re.findall(r'\b(\d{2})[- ]years?[- ]old\b',prompt)
    if (len(age)!=1 or int(age[0])<18 or age[0]+'-year-old' not in seen
        or '2d' not in prompt or '2d' not in seen or '2d' not in str(rev.get('content_type')).lower()
        or not all(p in seen for p in ('facing forward','facial expression','hair','hands are empty','neutral background'))
        or not all(p in reason for p in ('correct hairstyle','apparent age','empty hands'))
        or re.search(r'\b(?:additional|extra|multiple|another|two people|second person|obscured|occluded|distorted|blurred|missing|older|younger|holds|holding|artifact|deformed|3d|wrong|not|except|inconsistent|different|mismatch|incorrect)\b',seen+' '+reason)):
        return False
    match=re.fullmatch(r'(necktie|scarf|ribbon) color is incorrectly (?:dark |light |navy |muted ){0,2}(blue|red|green|gray), needs adjustment to (?:the )?(?:required )?(?:light |muted |dark ){0,2}\2(?:[- ]gray)?\.?',errors[0].strip(),re.I)
    return bool(match and all(match[1].lower() in t for t in (prompt,seen,reason)))


def shade_unlocked(agent,ident):
    source=getattr(agent,'source',None)
    if not source or re.search(r'领带|围巾|丝带|服饰|服装|造型锁定|\b(?:tie|necktie|scarf|ribbon|wardrobe|costume)\b',source,re.I):
        return False
    for c in (agent.s.data.get('plan') or {}).get('clips',[]):
        req=(c.get('asset_requirements') or {}).get(ident) or {}
        if req.get('absent') or re.search('necktie|scarf|ribbon',str(req),re.I):return False
    return True


_ORNAMENT = r'\b(?:hair[ -]?clips?|barrettes?|hairpins?|hair[ -]?bows?)\b|发夹|发卡|发饰|发簪|蝴蝶结'
_SIDE = r'\b(?:left|right|side|asymmetr\w*|mirror\w*|switch\w*|swap\w*)\b|左|右|换边|镜像|对称'
_SCOPE = 'identity_only_accessory_side'


def accessory_side(v,spec):
    """Recognize a reviewed cosmetic side mismatch, never infer quality from score alone."""
    review = v.get('review') or {}
    if (v.get('kind')!='image' or v.get('generator')!='qwen_image'
            or v.get('feedback_accepted') is not False or v.get('character_age_defects')
            or v.get('visual_style_conflict') or review.get('decision')!='revise'
            or review.get('content_type') not in ('image','still image')
            or type(review.get('score')) not in (int,float) or not 4<=review['score']<=5):
        return None
    events,issues=review.get('observed_events'),review.get('findings')
    reason=review.get('reason')
    if not (isinstance(events,list) and events and isinstance(issues,list) and issues
            and all(isinstance(x,str) and x.strip() for x in events+[reason])):return None
    defects=[]
    for item in issues:
        msg=item.get('defect') if isinstance(item,dict) else item
        if not isinstance(msg,str):return None
        if re.fullmatch(r'all other (?:specified )?requirements (?:for the canonical portrait )?are met\.?',msg,re.I):continue
        defects.append(msg)
    if len(defects)!=1:return None
    text=' '.join(events).lower()
    all_text=' '.join([text,reason,defects[0]]).lower()
    if re.search(r'\b(?:occluded|obscured|missing|distorted|deformed|blurred|blurry|artifact[s]?|damaged|holding|holds|older|younger|additional|duplicate|multiple|another|second person|mismatched|inconsistent|wrong|malformed)\b',all_text):return None
    if not (re.search(r'front[- ]facing',text) and 'hands' in text and 'empty' in text
            and re.search(r'no (?:extra |other )?[^.]{0,45}people',text)
            and re.search(r'\b(?:uniform|outfit|wears|wearing|clothing)\b',text)
            and re.search(r'\b(?:age|young|adult|\d{2}s)\b',text)):return None
    if not re.search(r'all other (?:specified )?(?:specifications|requirements)[^.]{0,220}(?:are met|are satisfied|match)',all_text):return None
    key=re.search(_ORNAMENT,str(spec.get('prompt','')),re.I)
    if not key:return None
    token=re.escape(key.group().lower())
    for side,expected in [('right','left'),('left','right')]:
        if (re.search(token+r'[^.;]{0,65}\b'+expected+r' ear',spec['prompt'],re.I)
                and re.search(token+r'[^.;]{0,65}\b'+side+r' ear',text)
                and all(re.search(token+r"[^.;]{0,65}\b"+side+r" ear[^.;]{0,210}\b"+expected+r" ear",x,re.I)
                        for x in (reason,defects[0]))
                and not re.search(r'\b(?:and|also|plus|but)\b|[;\n]',defects[0],re.I)):
            return side
    return None


def side_unlocked(agent,ident,spec):
    # Only an inferred cosmetic preference can yield. Explicit user constraints,
    # staged appearances, plot-side evidence and any prior casting stay binding.
    source=getattr(agent,'source','')
    if not isinstance(source,str) or not source.strip() or re.search(_ORNAMENT,source,re.I):return False
    data=agent.s.data
    plan=data.get('plan') or {}
    cast=agent.config.get('generation_contract',{}).get('cast',{})
    role=spec.get('character_role')
    family=plan.get('character_reference_stages',{}).get(role,{})
    if (not eligible(spec,agent.config) or not agent.config.get('production_assets_enabled')
            or len(family.get('stages',[]))!=1 or not plan.get('clips')):return False
    for c in plan['clips']:
        if re.search(_ORNAMENT,str((c.get('asset_requirements') or {}).get(ident)),re.I):return False
    fields=[spec.get('description'),cast.get(role,{}).get('description'),plan['clips']]
    for line in json.dumps(fields,ensure_ascii=False).split('"'):
        if re.search(_ORNAMENT,line,re.I) and re.search(_SIDE,line,re.I):return False
    return True


# An intact hand is not malformed anatomy. Separate invented backstory
# details from source constraints, narrative actions and explicit asset locks.
_DETAIL_SCOPE='identity_only_optional_detail'
_MARKS={
 'finger':r'断指|残指|缺指|半截|手指|食指|拇指|小指|无名指|中指|finger|thumb|digit|amputat|stump',
 'scar':r'伤疤|疤痕|刀疤|胎记|伤痕|scar\b|birthmark',
 'freckle':r'雀斑|痣|freckle|\bmole\b',
}

def optional_detail(v,spec):
    rev=v.get('review') or {}
    issues=rev.get('findings')
    events=rev.get('observed_events')
    if (v.get('feedback_accepted') is not False or v.get('kind')!='image'
        or v.get('generator')!='qwen_image' or spec.get('role')!='character'
        or v.get('character_age_defects') or v.get('visual_style_conflict')
        or rev.get('decision')!='revise' or rev.get('content_type') not in ('image','still image','still_image')
        or type(rev.get('score')) not in (int,float) or not 3<=rev['score']<=5
        or not isinstance(issues,list) or len(issues)!=1 or not isinstance(issues[0],dict)
        or issues[0].get('severity') not in ('minor','major')
        or not isinstance(events,list) or not events
        or not all(isinstance(t,str) and t.strip() for t in events+[rev.get('reason'),issues[0].get('detail')])):return
    checks=rev.get('reference_check')
    if checks is not None and (not isinstance(checks,dict) or not all(checks.get(k) is True for k in
       ('identity_ok','style_ok','clean_ok','single_subject_ok','no_other_defects'))):return
    seen=' '.join(events).lower()
    issue=issues[0]['detail'].lower()
    text=' '.join([seen,rev['reason'].lower(),issue])
    if (not re.search(r'\bsingle\b|no other people',seen)
        or not re.search(r'face.{0,25}(?:fully unobstructed|clearly visible)',seen)
        or not re.search(r'hands (?:are )?empty|empty hands',seen)
        or not re.search(r'\bhair\b',seen) or not re.search(r'uniform|robe|clothing|costume|outfit',seen)
        or re.search(r'\b(?:wrong|mismatch|extra fingers?|missing prop|different person|inconsistent|multiple|duplicate|obscured|occluded|blurred|distorted|malformed|deformed|artifact|another person|second person|younger|older|incorrect age|style conflict)\b|错人|多人|变形|遮挡|身份不符',text)):return
    request=str(spec.get('prompt','')).lower()
    for kind,rx in _MARKS.items():
        if not all(re.search(rx,x) for x in (request,issue,seen,rev['reason'].lower())):continue
        if kind=='finger':
            if (re.search(r'finger.{0,22}(?:missing|lost)|(?:missing|lost).{0,22}finger',request)
                and all(re.search(r'finger.{0,26}(?:fully intact|fully complete)',x) for x in (seen,issue))
                and re.search(r'missing|lost',issue)):return kind
        elif re.search(r'absent|not visible|not present|missing',issue) and not re.search(r'injur|bleed|wound',text):
            return kind


def unrequired(agent,ident,spec,kind):
    if not kind or not agent.config.get('production_assets_enabled') or not getattr(agent,'source',None):return False
    rx=_MARKS[kind]
    if re.search(rx+'|严格还原|必须保持|strictly match|exactly match',agent.source,re.I):return False
    plan=agent.s.data.get('plan') or {}
    family=(plan.get('character_reference_stages') or {}).get(spec['character_role'],{})
    if len(family.get('stages',[]))!=1:return False
    if not plan.get('clips'):return False
    # Do not treat generated costume descriptions as dialogue or plot.
    for clip in plan['clips']:
        if ident in (clip.get('asset_requirements') or {}):return False
        if re.search(rx,json.dumps(clip.get('dialogue',[]),ensure_ascii=False),re.I):return False
        action=json.dumps({k:clip.get(k) for k in ('action','director_beats','render_spec','camera_contract')},ensure_ascii=False)
        if re.search(rx,action,re.I) and re.search(r'认出|辨认|凭证|特写|证明|切断|砍断|recogniz|identif|proof|macro|close.up|sever|chop off|amputat',action,re.I):return False
    from .storage import read
    root=getattr(agent.s,'run',None)
    if not root:return False
    scripts=sorted((Path(root)/'artifacts').glob('screenplay_[0-9]*.json'))
    if not scripts:return False
    script=read(scripts[-1],{}) or {}
    return bool(script.get('scenes')) and not re.search(rx,json.dumps([script.get('synopsis'),script['scenes']],ensure_ascii=False),re.I)


def proof(v,spec):
    stage=v.get('character_stage_generation') or {}
    if not (spec.get('id') and spec.get('id') == stage.get('image_asset_id') == stage.get('canonical_image_asset_id')
            and spec.get('character_role') == stage.get('role') and spec.get('character_stage') == stage.get('stage')
            and stage.get('image_sha256') == v.get('sha256') and stage.get('parent_sha256') is None
            and (framing_only(v) or styling_only(v,spec) or shade_only(v,spec) or accessory_side(v,spec) or optional_detail(v,spec))):
        return None
    fields=[spec,v['review'],stage,v.get('prompt'),v.get('version'),v['sha256']]
    scope='canonical_identity_only' if framing_only(v) else 'identity_with_styling_warning'
    if shade_only(v,spec):scope='identity_only_accessory_shade'
    if accessory_side(v,spec):scope=_SCOPE
    if optional_detail(v,spec):scope=_DETAIL_SCOPE
    return {'scope':scope,'new_generation':False,
            'evidence':hashlib.sha256(json.dumps(fields,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}


def usable(v,spec):
    return bool(v.get('identity_only') and v['identity_only']==proof(v,spec))


def recover(agent,ident,row,version):
    spec = row['spec']
    limit=(agent.config.get('character_reference_policy') or {}).get('max_candidates_per_stage',2)
    if type(limit) is not int or limit not in range(1,7):return False
    slots=range(1,limit+1)
    if (version!=1 or row.get('versions') or ident!=spec.get('id')
            or not eligible(spec,agent.config) or spec.get('stage_candidate_limit')!=limit):
        return False
    attempts=row.get('lifecycle_attempts',{})
    if set(attempts) != {'1/'+str(i) for i in slots}:
        return False
    for take in slots:
        rec=attempts['1/'+str(take)]
        actual=rec.get('actual') or {}
        if (rec.get('failure') or rec.get('version')!=version or rec.get('take')!=take
                or actual.get('version')!=version or actual.get('feedback_accepted') is not False):
            return False
    for take in sorted(reversed(slots),key=lambda t: not framing_only(attempts['1/'+str(t)]['actual'])):
        original=attempts['1/'+str(take)]['actual']
        evidence=proof(original,spec)
        if not evidence:continue
        if evidence['scope']=='identity_only_accessory_shade' and (
            take!=limit or not shade_unlocked(agent,ident) or agent.s.data.get('asset_usage')
            or agent.s.data.get('selected') or agent.s.data.get('candidates')
            or not agent.config.get('production_assets_enabled')):continue
        if evidence['scope']=='identity_with_styling_warning' and not unlocked_style(agent,ident,spec):
            continue
        if evidence['scope']==_DETAIL_SCOPE:
            kind=optional_detail(original,spec)
            if not unrequired(agent,ident,spec,kind):continue
            if not all(optional_detail(rec['actual'],spec)==kind and proof(rec['actual'],spec)
                       and Path(rec['actual']['path']).is_file() and sha(rec['actual']['path'])==rec['actual']['sha256']
                       for rec in attempts.values()):continue
        if evidence['scope']==_SCOPE:
            if (take!=limit or agent.s.data.get('asset_usage') or agent.s.data.get('selected')
                    or agent.s.data.get('candidates') or not side_unlocked(agent,ident,spec)):continue
        image=Path(original['path'])
        if not image.is_file() or sha(image)!=original['sha256']:return False
        agent.s.check_stop()
        derived={**deepcopy(original),'identity_only':evidence}
        row.update(generation=version,pending_version=None,pending_prompt=None,
                   active_reference_version=version,dependency_state='ready_with_warnings')
        row.pop('last_generation_failure',None)
        agent.registry.publish(ident,derived)
        agent.s.event('portrait_identity_only',scope=evidence['scope'],asset_id=ident,take=take,version=version,
                      media_sha256=derived['sha256'],original_decision='revise',new_generation=False)
        return True


def reconcile(agent,ident,row):
    from . import asset_lifecycle as al
    if (row.get('dependency_state')!='blocked' or row.get('spec',{}).get('role')!='character'
            or row.get('blocked_input_sha256')!=al.input_digest(row)):
        return False
    return recover(agent,ident,row,row.get('pending_version'))
