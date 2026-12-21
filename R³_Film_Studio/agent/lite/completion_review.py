"""One observation set and one advisory director; media findings remain explicit."""
from . import sound_stage
from copy import deepcopy
from pathlib import Path
import json
import re

from .storage import Pending, Unavailable, key, sha, write
from . import evidence_policy

VERSION='completion_observed'
CHECK_CONTRACT='dimension_evidence'
OBSERVATION_PROTOCOL=VERSION+'/'+CHECK_CONTRACT
VISUAL=('identity_continuity','scene_continuity','visual_quality')
AV=('speech_completeness','dialogue_naturalness','sentence_ending','source_binding',
    'lip_sync','sound_event_alignment','audio_quality','unexpected_music')


VISUAL_REFERENCE_PROTOCOL = 'bound_visual_reference'
_FACE_FEATURE = re.compile(r'\b(?:eyes?|eyebrows?|brows?|nose|nostrils?|jaw|chin|cheekbones?|mouth|ears?|hairline|beard|facial geometry)\b|眼睛|眼距|眉毛|眉骨|鼻梁|鼻翼|鼻尖|下颌|下巴|颧骨|嘴唇|耳廓|发际线|面部结构', re.I)


def _review_protocol(agent, cid, take, proposed):
    """Continue any paid partial review under its original protocol, never a new name."""
    from .storage import read
    prefix = f'completion/review/{cid}/{take}/'
    existing = set()
    for path in (agent.s.run/'calls').glob('*/request.json'):
        name = read(path, {}, attempts=1).get('name', '')
        if isinstance(name,str) and name.startswith(prefix):
            match=re.fullmatch(r'(.+)/(?:visual|audiovisual|voice_identity|director)(?:/format_[1-3])?',name[len(prefix):])
            if match:existing.add(match[1])
    if len(existing)>1:
        raise Pending('Existing completion review protocols conflict; retain paid requests',status='needs_review_reconciliation')
    protocol = next(iter(existing), proposed)
    return protocol, VISUAL_REFERENCE_PROTOCOL in protocol


def _visual_authority(agent, candidate):
    """Use actual registered bytes for known visible roles, not appearance prose."""
    from . import character_stages, film_style
    source = candidate['source_clip']; config = agent.config
    cast = _dict(_dict(config.get('generation_contract')).get('cast'))
    references = {row['id']:row for row in candidate.get('references',[]) if row.get('kind')=='image'}
    catalog = {row['id']:row for row in agent.catalog()} if callable(getattr(agent,'catalog',None)) else {}
    visible = source.get('visible_roles')
    if not isinstance(visible,list):
        visible = [role for role,spec in cast.items() if spec.get('image_asset_id') in references]
    bindings = {row.get('role'):row for row in _dict(candidate.get('binding_contract')).get('visual_role_bindings',[])}
    roles, missing, media = [], [], []
    for role in dict.fromkeys(visible):
        if role not in cast: continue
        stage = _dict(source.get('character_stage_bindings')).get(role) if character_stages.enabled(config) else None
        ident = stage['image_asset_id'] if stage else cast[role]['image_asset_id']
        actual = references.get(ident)
        if stage:
            # A state-incompatible image may have been explicitly omitted during dispatch.
            # Keep the catalog stage image as a review comparator without attributing it to H3.
            fallbacks = [r for r in source.get('reference_image_fallbacks', [])
                         if r.get('asset_id') == ident and r.get('mode') == 'omitted']
            if fallbacks:
                frozen = [r for r in _dict(candidate.get('binding_contract')).get('reference_image_fallbacks', [])
                          if r.get('asset_id') == ident]
                row = fallbacks[0]
                canonical = stage['canonical_image_asset_id']
                locked = config.get('industrial_production') or {}
                protected = set(locked.get('locked_asset_states', ())) | set(locked.get('locked_asset_views', ()))
                if (len(fallbacks) != 1 or frozen != fallbacks or not config.get('production_assets_enabled')
                        or ident in protected or row.get('selected_sha256', False) is not None
                        or not re.fullmatch(r'[0-9a-f]{64}', str(row.get('original_binding_sha256', '')))
                        or not row.get('requirements') or actual is not None or role in bindings
                        or any(ref['id'] == canonical or ref.get('character_stage_authority', {}).get(
                            'canonical_image_asset_id') == canonical for ref in references.values())):
                    raise Pending('Character stage omission conflicts with the original binding for '+role,
                                  status='needs_binding_clarification')
            else:
                actual = character_stages.resolve_image(source,role,references,config)
        if actual is None and not stage:
            aliases = [row for row in cast[role].get('approved_image_aliases',[]) if row.get('asset_id') in references]
            if len(aliases)==1:
                alias=aliases[0]; actual=references[alias['asset_id']]
                if alias.get('parent_image_asset_id')!=ident or alias.get('sha256')!=actual.get('sha256'):
                    raise Pending('Visual identity alias differs from its approved image',status='needs_binding_clarification')
        card = catalog.get(ident) or actual
        if card is None:
            missing.append(role); continue
        for image in [card]+([actual] if actual is not None else []):
            if (image.get('kind')!='image' or not Path(image.get('path','')).is_file()
                    or sha(image['path'])!=image.get('sha256')):
                raise Pending('Visual identity reference bytes changed for '+role,status='needs_binding_clarification')
        if stage:
            character_stages.resolve_image(source,role,{ident:card},config)
        label = f'IDENTITY_{len(roles)+1}'
        row = {'role':role,'label':label,'asset_id':card['id'],'sha256':card['sha256'],
               'bound_image_sha256':actual.get('sha256') if actual else None,
               'subject_label':bindings.get(role,{}).get('subject_label'), 'stage':stage.get('stage') if stage else None}
        roles.append(row); media.append({'path':card['path'],'label':label+' registered identity image for '+role+'; identity only, not an observed film event'})
    resolver = getattr(film_style,'for_agent',None)
    style = resolver(agent) if resolver else film_style.normalize(getattr(agent,'film_visual_style',None) or config.get('film_visual_style'),config.get('source_text_sha256'))
    authority = {'version':VISUAL_REFERENCE_PROTOCOL,'media_sha256':candidate['receipt']['sha256'],
                 'seconds':candidate['receipt']['seconds'],'roles':roles,'missing_roles':missing,'film_visual_style':style}
    authority['id']=key(authority)
    return authority, media


def _visual_reference_findings(raw, authority):
    """Only comparable actual face evidence or a typed medium mismatch blocks release."""
    findings=[]; observations=[]
    def finding(ident, category, observation, time_s=None, *, confirmed=False, role=None):
        value={'id':ident,'role':'visual','category':category,'severity':'major' if confirmed else 'uncertain',
               'kind':'observed_content_defect' if confirmed else 'review_uncertain','state':'open',
               'observation':observation,'time_s':time_s,'visual_authority_id':authority['id']}
        if role is not None:value['canonical_role']=role
        findings.append(value)
    def timed(value):
        if type(value) in (int,float): return 0<=value<=authority['seconds']
        if isinstance(value,str):
            match=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*s?\s*[-–~]\s*(\d+(?:\.\d+)?)\s*s?\s*',value)
            if not match:return False
            value=[float(v) for v in match.groups()]
        return (isinstance(value,(list,tuple)) and len(value)==2
                and all(type(v) in (int,float) for v in value) and 0<=value[0]<value[1]<=authority['seconds'])
    for index,row in enumerate(_rows(_dict(raw).get('unexpected_faces')),1):
        if (isinstance(row,dict) and row.get('foreground_participant') is True
                and row.get('distinct_unlisted_face') is True and not authority['missing_roles']
                and row.get('status')=='defect' and timed(row.get('time_s')) and _grounded(row)
                and isinstance(row.get('face_evidence'),str) and _FACE_FEATURE.search(row['face_evidence'])):
            finding(f'visual:unlisted_face:{index}','unexpected_cast',deepcopy(row),row['time_s'],confirmed=True)
    for index,row in enumerate(_rows(_dict(raw).get('extra_bodies')),1):
        if (isinstance(row,dict) and not authority['missing_roles'] and authority['roles']
                and type(row.get('simultaneous_principals')) is int
                and row['simultaneous_principals']>len(authority['roles'])
                and row.get('independent_body') is True and row.get('reflection_or_image') is False
                and row.get('status')=='defect' and timed(row.get('time_s')) and _grounded(row)
                and isinstance(row.get('positions'),list)
                and len(set(v.strip().casefold() for v in row['positions'] if isinstance(v,str) and v.strip()))==row['simultaneous_principals']):
            finding(f'visual:extra_body:{index}','unexpected_cast',deepcopy(row),row['time_s'],confirmed=True)
    checks=_rows(_dict(raw).get('identity_checks'))
    for index,ref in enumerate(authority['roles'],1):
        matches=[row for row in checks if isinstance(row,dict) and row.get('role')==ref['role'] and row.get('reference_label')==ref['label']]
        comparisons=[]
        for check in matches or [{}]:
            face=check.get('face_comparable') is True and check.get('comparison_basis')=='facial_features'
            first=check.get('reference_face_evidence',''); current=check.get('current_face_evidence','')
            evidenced=bool(face and isinstance(first,str) and isinstance(current,str) and _FACE_FEATURE.search(first)
                       and _FACE_FEATURE.search(current) and _grounded(check) and timed(check.get('time_s')))
            confirmed=bool(evidenced and check.get('status')=='defect' and first.strip().casefold()!=current.strip().casefold())
            comparisons.append((check,evidenced,confirmed))
        check,evidenced,confirmed=max(comparisons,key=lambda row:(row[2],row[1]))
        observations.append({'role':ref['role'],'reference_label':ref['label'],'raw_check':deepcopy(check),
                             'comparable_face_evidence':bool(evidenced),'confirmed_contradiction':confirmed})
        if confirmed or not (evidenced and check.get('status')=='clear'):
            finding(f'visual:reference_identity:{index}','identity_continuity',
                    check.get('observation') or 'No comparable actual face evidence for registered role '+ref['role'],
                    check.get('time_s'),confirmed=confirmed,role=ref['role'])
    for index,role in enumerate(authority['missing_roles'],1):
        finding(f'visual:missing_identity:{index}','identity_continuity','Registered visible role has no verified identity image: '+role,role=role)
    style=authority.get('film_visual_style')
    if style:
        check=_dict(_dict(raw).get('style_observation')); observed=check.get('observed_medium')
        from . import film_style
        evidenced=check.get('comparison_basis')=='rendering_medium' and _grounded(check) and timed(check.get('time_s'))
        confirmed=bool(evidenced and check.get('status')=='defect' and film_style.medium_conflicts(style, observed))
        observations.append({'style_check':deepcopy(check),'confirmed_contradiction':confirmed})
        if confirmed or not (evidenced and check.get('status')=='clear' and observed==style.get('medium')):
            finding('visual:declared_style','style_consistency',check.get('observation') or 'Declared film style lacks an actual rendering-medium observation.',check.get('time_s'),confirmed=confirmed)
    return findings, {'version':VISUAL_REFERENCE_PROTOCOL,'authority':authority,'observations':observations,
                      'blocking_findings':[deepcopy(row) for row in findings if row['severity']=='major']}


def confirmed_visual_contradictions(candidate):
    review=_dict(candidate.get('review')); proof=review.get('visual_reference_checks')
    if proof is None:return []  # Original paid reviews keep their original scope.
    authority=_dict(_dict(proof).get('authority')); original={k:v for k,v in authority.items() if k!='id'}
    if (_dict(proof).get('version')!=VISUAL_REFERENCE_PROTOCOL or authority.get('id')!=key(original)
            or authority.get('media_sha256')!=_dict(candidate.get('receipt')).get('sha256')
            or authority.get('media_sha256')!=review.get('media_sha256')):
        raise Pending('Visual release evidence differs from the actual candidate; retain it',status='needs_review_reconciliation')
    return [row for row in _rows(proof.get('blocking_findings')) if isinstance(row,dict)
            and row.get('visual_authority_id')==authority['id'] and row.get('severity') in ('major','critical')
            and row.get('category') in ('identity_continuity','style_consistency','unexpected_cast') and row.get('kind')=='observed_content_defect']


VISUAL_REFERENCE_GUIDE = '''
The supplied IDENTITY images are actual SHA-bound registered role references, not film observations.
Inspect every angle for an additional unlisted foreground participant doing a story action.
Check both frame edges and the foreground for an unplanned profile or a second body duplicating a visible actor.
Report extra_bodies:[] or [{status:"defect", simultaneous_principals:integer, independent_body:true,
reflection_or_image:false, positions:[distinct screen location of each principal simultaneously visible],
observation, time_s}]. Require visible separate bodies in the same frame, grounded by positions and action.
Exclude mirrors, photos, crowds, shadows, a single isolated hand and legitimate changes of angle.
Do not infer an extra person from clothing alone. For a clear face also return unexpected_faces.
Return unexpected_faces:[] or [{status:"defect",foreground_participant:true,distinct_unlisted_face:true,
face_evidence,observation,time_s}]. Give facial features, which person acts, and why distinct from the
listed cast. Exclude background crowds, reflections, photos, isolated hands and indistinct silhouettes.
Use numeric seconds relative to CURRENT for all time_s values.
For each listed visible role, first identify the observable action or position used to distinguish that role,
then compare its visibly comparable current face with that role's exact IDENTITY image. Assess whether the
action assigned to a role is performed by the face registered for it when the action and face are both visible.
When both people appear, report each independently and say when the face performing the assigned action
instead matches the other reference. Mark ambiguous actions or indistinguishable faces unknown.
Use actual facial features and geometry (eyes, nose, jaw, chin), never infer a match or mismatch from clothing,
gender, a name, target prose or a rear-view silhouette alone. Return identity_checks:[{role,reference_label,
status:"clear|defect|unknown",face_comparable:boolean,comparison_basis:"facial_features|wardrobe_only|unobservable",
reference_face_evidence,current_face_evidence,observation,time_s}]. Use the exact listed role/reference_label and concrete facial details. Unknown is correct when a face cannot be compared.
If film_visual_style is supplied, observe CURRENT's actual rendering medium separately and return
style_observation:{status:"clear|defect|unknown",comparison_basis:"rendering_medium",observed_medium:
"2d|3d|clay|stop_motion|graphic|live_action|mixed|unknown",observation,time_s}. Do not infer medium from the brief or reference.
An allowed literal inscription/quotation is a visible image target, not proof of speech or identity.
'''


def can_start(agent,cid,take):
    """No new protocol may replace an already submitted original review."""
    from .storage import read
    prefix=f'review_panel/{cid}/{take}/'
    return not any(read(p,{}).get('name','').startswith(prefix)
        for p in (agent.s.run/'calls').glob('*/request.json'))


def _dict(value):
    return value if isinstance(value,dict) else {}


def _rows(value):
    return value if isinstance(value,list) else []


def _grounded(item):
    observation = item.get('observation')
    def content(value):
        if isinstance(value,str):
            return value.strip().lower().strip('.!。 ') not in ('','clear','defect','unknown','observed','not_applicable','not applicable','n/a','none')
        return isinstance(value,dict) and any(content(v) for k,v in value.items() if k not in ('status','time_s','start_s','end_s'))
    return bool(content(observation) and not evidence_policy.generic_limit(item))


def _checks(raw):
    """Canonical request view; a conflicting alias can never override a defect."""
    checks={};audit=[]
    severity={'defect':3,'unknown':2,'not_applicable':1,'clear':0}
    for original,item in _dict(raw.get('checks')).items():
        category=evidence_policy.canonical_category(original)
        item=_dict(item)
        if category in checks and checks[category] != item:
            audit.append({'reason':'conflicting_check_aliases','category':category,'source_category':original,
                'original_checks':deepcopy(raw.get('checks'))})
            prior=checks[category]
            # Missing evidence is unknown even when the status string says clear.
            rank=lambda row:severity.get(row.get('status'),2) if _grounded(row) else 2
            if rank(item)>rank(prior):checks[category]=deepcopy(item)
        else:checks[category]=deepcopy(item)
    return checks,audit


def timed_observations(role,p,seconds):
    """Index current-clip time spans. A prior shot must never corroborate a miss here."""
    import re
    if p.get('status')!='observed' or not isinstance(seconds,(int,float)):
        return {}
    out={}; ambiguous=set()
    for i,event in enumerate(p.get('observed_events') or [],1):
        if not isinstance(event,dict):continue
        obs=event.get('observation'); span=event.get('time_s')
        if not isinstance(obs,str) or not obs.strip() or not isinstance(span,str):continue
        m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*s?\s*(?:to|-|–)\s*(\d+(?:\.\d+)?)\s*s?\s*',span)
        if not m:continue
        start,end=map(float,m.groups())
        if not 0<=start<end<=seconds+1/24:continue
        rec=dict(role=role,observation=obs,time_s=span,evidence_status='observed')
        out[f'{role}:observation:{i}']=rec
        key=f'{role}:observed_events:{start:g}-{end:g}'
        if key in out:ambiguous.add(key)
        out[key]=rec
    return {k:v for k,v in out.items() if k not in ambiguous}

def normalize(role,raw,required,*,optional=()):
    raw=_dict(raw);checks,audit=_checks(raw);findings=[];protocol_gaps=[]
    # Event summaries are useful for Replan, but independent dimension evidence
    # must not become eleven unknown content findings when this redundant list is
    # empty. Do not synthesize narrative events from check text.
    observed=raw.get('status')=='observed' and (bool(_rows(raw.get('observed_events')))
        or any(_grounded(item) for item in checks.values()))
    if raw.get('status')=='observed' and not _rows(raw.get('observed_events')):
        protocol_gaps.append({'kind':'missing_event_overview','role':role,
            'observation':'No event overview supplied; individual check evidence is evaluated separately.'})
    for category in (*required, *optional):
        item=_dict(checks.get(category));status=item.get('status');grounded=_grounded(item)
        if status=='defect' and grounded:
            findings.append({'id':f'{role}:check:{category}','role':role,'category':category,
                'severity':item.get('severity') if item.get('severity') in ('minor','major','critical') else 'major',
                'observation':item['observation'],'time_s':item.get('time_s'),'state':'open','kind':'observed_content_defect'})
        elif category in required and (
                status not in (('clear','not_applicable') if role=='audiovisual' else ('clear',)) or not grounded):
            findings.append({'id':f'{role}:check:{category}','role':role,'category':category,
                'severity':'uncertain','observation':item.get('observation','Required actual observation is missing'),
                'state':'open','kind':'review_uncertain'})
    for index,f in enumerate(_rows(raw.get('findings'))):
        if not isinstance(f,dict) or not f.get('observation') or evidence_policy.generic_limit(f):
            continue
        # Only explicitly typed observed defects request a new GPU candidate.
        if evidence_policy.owner(f.get('category')) not in (None,role):
            audit.append({'reason':'outside_reviewer_authority','original':deepcopy(f)});continue
        severity=f.get('severity','uncertain')
        findings.append({**deepcopy(f),'id':f'{role}:finding:{index+1}','role':role,'state':'open',
            'severity':severity if severity in ('major','critical','minor') else 'uncertain',
            'kind':'observed_content_defect' if severity in ('major','critical','minor') else 'review_uncertain'})
    return {'status':'observed' if observed else 'unknown','observed_events':_rows(raw.get('observed_events')),
        'checks':checks,'findings':findings,'filter_audit':audit,'raw_reply':deepcopy(raw),
        'check_contract':CHECK_CONTRACT,'protocol_gaps':protocol_gaps,
        'transcript':raw.get('heard_text',raw.get('transcript'))}


def _offscreen_lip_na(source,check):
    """An absent expected mouth needs no lip score, but still needs speech checks."""
    if not _grounded(check):return False
    observation=str(check.get('observation',''))
    if not re.search(r'off[ _-]?screen|out of (?:the )?frame|not visible|no (?:speaking )?mouth|画外|看不到.*嘴|无可见.*嘴',observation,re.I):
        return False
    lines=_rows(source.get('dialogue'));timeline=_rows(source.get('dialogue_timeline'))
    def visibility(index,line):
        value=line.get('on_screen_or_offscreen') or (_dict(timeline[index]).get('on_screen_or_offscreen') if index<len(timeline) else None)
        return str(value or '').lower().replace('-','_').replace(' ','_')
    return bool(lines) and all(visibility(index,_dict(line)) in ('off_screen','offscreen')
        for index,line in enumerate(lines))


def decision_findings(findings):
    """Normalize/deduplicate only ranking data; all original evidence is retained.

    Exact normalized descriptions plus overlapping times identify duplicates.
    Different wording, disjoint intervals and uncertain-vs-defect observations
    remain separate; there is no extra model reconciliation or voting.
    """
    from .closed_loop import intervals
    result=[]
    for finding in _rows(findings):
        if not isinstance(finding,dict):continue
        item=deepcopy(finding);original=item.get('category')
        item['category']=evidence_policy.canonical_category(original)
        if item['category']!=original:item['original_category']=original
        observation=item.get('observation')
        normalized=evidence_policy.normal(json.dumps(observation,ensure_ascii=False,sort_keys=True)
            if isinstance(observation,dict) else observation or '')
        times=intervals(item.get('time_s'))
        def duplicate(other):
            other_observation=other.get('observation')
            other_text=evidence_policy.normal(json.dumps(other_observation,ensure_ascii=False,sort_keys=True)
                if isinstance(other_observation,dict) else other_observation or '')
            other_times=intervals(other.get('time_s'))
            same_kind=(item.get('severity')=='uncertain')==(other.get('severity')=='uncertain')
            overlap=(not times and not other_times) or any(a<=d and c<=b for a,b in times for c,d in other_times)
            return bool(normalized and normalized==other_text and item.get('category')==other.get('category') and same_kind and overlap)
        prior=next((other for other in result if duplicate(other)),None)
        if prior is None:
            item['source_finding_ids']=[item['id']] if item.get('id') else []
            result.append(item)
        else:
            prior['source_finding_ids']=list(dict.fromkeys(prior['source_finding_ids']+([item['id']] if item.get('id') else [])))
            if {'uncertain':0,'minor':1,'major':2,'critical':3}.get(item.get('severity'),0)>{'uncertain':0,'minor':1,'major':2,'critical':3}.get(prior.get('severity'),0):
                prior['severity']=item['severity']
    return result


def quality(review):
    issues=decision_findings(review.get('findings'))
    complete=all(_dict(_dict(review.get('opinions')).get(r)).get('status')=='observed' for r in ('visual','audiovisual'))
    ok=complete and not issues
    return {'ok':ok,'complete':complete,'rank':None,'quality_status':'OK' if ok else 'draft/needs_review',
        'review_system':VERSION,'acceptance_basis':'actual_observations_not_director_label',
        'feedback_decision':'accept' if ok else 'revise' if any(f.get('severity') in ('major','critical') for f in issues) else 'keep_needs_review',
        'unresolved_findings':issues,'issue_ledger':issues,'retained_tradeoffs':[],
        'not_applicable_dimensions':list(dict.fromkeys(category
            for panel in _dict(review.get('opinions')).values() for category,item in _dict(_dict(panel).get('checks')).items()
            if isinstance(item,dict) and item.get('status')=='not_applicable' and _grounded(item)
            and not any(f.get('id')=='speech:unsupported_na:'+category for f in issues))),
        'protocol_gaps':[deepcopy(gap) for panel in _dict(review.get('opinions')).values() for gap in _rows(_dict(panel).get('protocol_gaps'))],
        'content_release_eligible':ok,
        'technical_progress_independent_of_content_acceptance':True}



VOICE_REFERENCE_AUTHORITY='host_voice_reference_authority'


def voice_reference_authority(source,cast,voices,labels,audio_sha256,render_bindings=()):
    """Facts of the actual blind-reference order, never a role-ID naming guess.

    This view is made only after the blind request. Canonical references used by
    the blind observer and an approved render variant are different authorities;
    neither a voice_r1 suffix nor a clone name can renumber neutral REF labels.
    """
    references=[{'reference_label':labels.get(r['id']),
        'canonical_voice_asset_id':r['id'],'audio_sha256':r['sha256'],
        'canonical_speakers':sorted(role for role,spec in cast.items()
            if spec.get('voice_asset_id')==r['id'])} for r in voices]
    occurrences=[{'script_index':i,'speaker':line.get('speaker'),
        'canonical_voice_asset_id':cast.get(line.get('speaker'),{}).get('voice_asset_id'),
        'expected_reference':labels.get(cast.get(line.get('speaker'),{}).get('voice_asset_id'))}
        for i,line in enumerate(_rows(source.get('dialogue')))]
    value={'version':VOICE_REFERENCE_AUTHORITY,'authority':'host_actual_reference_bytes',
        'current_audio_sha256':audio_sha256,'references':references,
        'expected_source_occurrences':occurrences,
        'actual_render_voice_bindings':deepcopy(_rows(render_bindings)),
        'neutral_labels_are_not_asset_ids':True,'role_id_suffix_is_not_reference_number':True,
        'comparison_scope':'canonical timbre references; an approved render variant does not renumber them',
        'timbre_observation_is_model_evidence_not_identity_ground_truth':True}
    value['id']=key(value)
    return value


def voice_activity_hint(blind,duration):
    # A timing guide only. No text, expected speaker, target time or role is supplied.
    import math
    def number(v):
        return type(v) in (int,float) and math.isfinite(v)
    if not number(duration) or not isinstance(blind,dict) or blind.get('status')!='completed' or blind.get('target_dialogue_supplied') is not False or blind.get('vad_unit')!='seconds_from_sample_indices':return []
    spans=[]
    for row in _rows(blind.get('vad')):
        if not isinstance(row,dict):return []
        a,b=row.get('start'),row.get('end')
        if not number(a) or not number(b) or not 0<=a<b<=duration+0.05 or (spans and a<spans[-1][1]):return []
        spans.append([a,b])
    return spans

def timing_gaps(raw,spans):
    if not spans:return []
    gaps=[]
    for i,u in enumerate(_rows(_dict(raw).get('utterances'))):
        a,b=_dict(u).get('start_s'),_dict(u).get('end_s')
        if type(a) not in (int,float) or type(b) not in (int,float) or not 0<=a<b:continue
        if not any(a<hi+0.15 and b>lo-0.15 for lo,hi in spans):
            gaps.append(dict(id='speech:voice_time:'+str(i),category='voice_identity',severity='uncertain',state='open',kind='review_uncertain',
                observation='Reported voice span does not overlap independent activity. Verify timing and speaker without relabeling any reference.',reported_seconds=[a,b]))
    return gaps

def spoken_windows(lines,blind,audio_sha):
    """Only exact, ordered ASR phrases with their original clock may corroborate a turn."""
    from .dialogue_integrity import tokens
    import math
    if not (audio_sha and isinstance(blind,dict) and blind.get('status')=='completed'
            and blind.get('target_dialogue_supplied') is False
            and blind.get('source_audio_sha256')==audio_sha):
        return []
    words=_rows(blind.get('words'))
    offset=0
    windows=[]
    last=0.
    for line in lines:
        target=tokens(_dict(line).get('text'))
        if not target:return []
        actual=[]
        start=None
        while len(actual)<len(target) and offset<len(words):
            row=_dict(words[offset]);offset+=1
            stamp=row.get('timestamp')
            if not isinstance(stamp,(tuple,list)) or len(stamp)!=2 or not all(
                type(t) in (float,int) and math.isfinite(t) for t in stamp):return []
            a,b=stamp
            if a<last-.05 or a<0 or b<=a:return []
            if start is None:start=a
            last=b
            actual.extend(tokens(row.get('text')))
        if actual!=target:return []
        windows.append([start,last])
    return windows if offset==len(words) else []


def turn_alignment(raw,source,blind,authority,duration):
    """Never zip a speaker to a fragment simply because row counts coincide."""
    import math
    from .dialogue_integrity import tokens
    lines=_rows(source.get('dialogue'))
    turns=_rows(_dict(raw).get('utterances'))
    if len(lines)!=len(turns) or len({x.get('expected_reference') for x in authority['expected_source_occurrences']})<2:
        return {}
    windows=spoken_windows(lines,blind,authority.get('current_audio_sha256'))
    issues={}
    last=0
    for i,(row,line) in enumerate(zip(turns,lines)):
        row=_dict(row)
        a,b=row.get('start_s'),row.get('end_s')
        heard=tokens(row.get('heard_text')) if isinstance(row.get('heard_text'),str) else []
        intended=tokens(_dict(line).get('text'))
        reason=None
        if not all(type(t) in (float,int) and math.isfinite(t) for t in (a,b)) or not 0<=a<b<=duration+.1 or a<last-.1:
            reason='Invalid or overlapping observation times'
        else:
            last=b
            if heard and heard!=intended:
                reason='Blind spoken words do not establish this complete line'
            elif windows and (b < windows[i][1]-.65 or a>=windows[i][1]+.15 or b<=windows[i][0]):
                reason='The observed turn does not cover the ASR phrase ending'
            elif not windows and not heard:
                reason='Missing line evidence for a multi-speaker comparison'
        if reason:
            issues[i]={'reason':reason,'reported_s':[a,b],
                       'blind_phrase_s':windows[i] if windows else None}
    return issues


def voice_identity_findings(raw,authority,*,unaligned=None):
    """One host-owned reading of the retained blind result; UNKNOWN stays unknown."""
    raw=_dict(raw);refs={r['reference_label']:r for r in authority['references']}
    occurrences=authority['expected_source_occurrences'];expected=list(occurrences)
    utterances=_rows(raw.get('utterances'))
    if len(expected)==1 and utterances:expected=expected*len(utterances)
    if raw.get('status')!='observed' or len(utterances)!=len(expected) or any(x.get('expected_reference') is None for x in expected):
        return [{'id':'speech:voice_observation','category':'voice_identity','severity':'uncertain',
            'state':'open','kind':'review_uncertain','host_reference_authority_id':authority['id'],
            'observation':'Independent current voice observation or canonical reference is incomplete; no identity inferred from an asset name.'}]
    findings=[]
    for i,(utterance,occurrence) in enumerate(zip(utterances,expected)):
        utterance=_dict(utterance);label=occurrence['expected_reference'];match=utterance.get('match')
        if unaligned and i in unaligned:
            findings.append({'id':f'speech:voice_alignment:{i}','category':'voice_identity',
                'state':'open','severity':'uncertain','kind':'review_uncertain',
                'host_reference_authority_id':authority['id'],'source_script_index':occurrence['script_index'],
                'observation':{'alignment':unaligned[i],'raw_blind_report':deepcopy(utterance),
                    'interpretation':'Unverified turn. Do not assign its timbre to this role or recommend voice changes.'}})
            continue
        known=isinstance(match,str) and match in set(refs)|{'none','mixed'}
        grounded=bool(utterance.get('observation') and utterance.get('contrastive_observation'))
        determinate=grounded and known and utterance.get('status') in ('clear','defect')
        if determinate and utterance.get('status')=='clear' and match==label:continue
        wanted=refs.get(label,{});observed=refs.get(match,{}) if isinstance(match,str) else {}
        findings.append({'id':f'speech:voice_identity:{i}','category':'voice_identity','state':'open',
            'severity':'major' if determinate and (utterance.get('status')=='defect' or match!=label) else 'uncertain',
            'kind':'observed_content_defect' if determinate else 'review_uncertain',
            'observation':deepcopy(utterance),'expected_reference':label,'observed_reference':match,
            'source_script_index':occurrence['script_index'],
            'expected_canonical_voice_asset_id':wanted.get('canonical_voice_asset_id'),
            'expected_reference_audio_sha256':wanted.get('audio_sha256'),
            'observed_canonical_voice_asset_id':observed.get('canonical_voice_asset_id'),
            'observed_reference_audio_sha256':observed.get('audio_sha256'),
            'host_reference_authority_id':authority['id'],'mapping_reinterpretation_allowed':False})
    return findings


def guard_voice_decision(raw,authority):
    """Keep director prose raw in the audit; it cannot become reference authority."""
    clean=deepcopy(_dict(raw));audit=[]
    if authority is None:return clean,audit
    original_reason=clean.get('reason')
    audit.append({'kind':'director_voice_commentary_is_advisory',
        'original_director_reason':original_reason,
        'host_voice_reference_authority_id':authority['id'],
        'reason':'Only submitted reference labels and media SHA define the mapping; original director artifact is retained.'})
    kept=[]
    for finding in _rows(clean.get('additional_findings')):
        if isinstance(finding,dict) and finding.get('category') in (
                'voice_identity','voice_reference_identity','voice_reference_mapping','speaker_consistency'):
            audit.append({'kind':'outside_director_voice_authority','original':deepcopy(finding),
                'host_voice_reference_authority_id':authority['id']})
        else:kept.append(finding)
    clean['additional_findings']=kept
    mapping='; '.join(str(r['reference_label'])+'='+r['canonical_voice_asset_id']+
        ' [audio SHA '+r['audio_sha256']+']' for r in authority['references']) or 'canonical references unavailable'
    expected='; '.join(str(r['speaker'])+' expects '+str(r['expected_reference'])
        for r in authority['expected_source_occurrences'])
    clean['reason']='Host voice-reference authority: '+mapping+'. '+expected+(
        '. Neutral labels cannot be inferred from role-ID suffixes or approved variant names. '
        'Retained blind findings remain unresolved unless their actual evidence supports a match; '
        'other recommendations and checked narrative observations remain separate.')
    clean.update(host_voice_reference_authority_id=authority['id'],
        voice_mapping_reinterpretation_allowed=False,
        voice_reference_proposals_require_registry_validation=True)
    return clean,audit

def cut_context(previous, current):
    """Specify which subjects can be compared; observations must still come from frames."""
    def target(clip):
        return {'scene_id':clip.get('scene_id'), 'visible_roles':clip.get('visible_roles'),
                'camera': (clip.get('render_spec') or {}).get('camera')}
    return {'previous':target(previous['clip']) if previous and 'clip' in previous else None,
            'current':target(current)}


def visual_requirements(previous, current):
    """Require cross-shot identity evidence only when there are comparable subjects."""
    if previous is None:
        return tuple(name for name in VISUAL if name != 'identity_continuity')
    earlier = (previous.get('clip') or {}).get('visible_roles')
    visible = current.get('visible_roles')
    if isinstance(earlier, list) and isinstance(visible, list) and not set(earlier).intersection(visible):
        return tuple(name for name in VISUAL if name != 'identity_continuity')
    return VISUAL


def review(agent,cid,candidate):
    from .review import visual_frames
    from . import binding_contract, clip_structure
    receipt=candidate['receipt'];source=candidate['source_clip'];take=candidate['take']
    if sha(receipt['path'])!=receipt['sha256'] or sha(receipt['audio_path'])!=receipt['audio_sha256']:
        raise Pending('Completion review media bytes differ from the original receipt')
    from . import dialogue_integrity
    strict = candidate.get('dialogue_integrity_version') == dialogue_integrity.VERSION
    binding = _dict(candidate.get('binding_contract'))
    sampled_cuts = binding.get('h3_prompt_profile') == binding_contract.CINEMATIC_PROMPT_PROFILE
    protocol = OBSERVATION_PROTOCOL + '/literal_speech' if strict else OBSERVATION_PROTOCOL
    if sampled_cuts:
        protocol += '/sampled_coverage'
    proposed = protocol+'/'+VISUAL_REFERENCE_PROTOCOL
    protocol, anchored_review = _review_protocol(agent,cid,take,proposed)
    authority, identity_images = _visual_authority(agent,candidate) if anchored_review else (None,[])
    name=f'completion/review/{cid}/{take}/{protocol}'
    previous=agent.s.data['selected'][-1] if agent.s.data['selected'] else None
    actual=evidence_policy.media_facts(candidate,previous)
    cut_targets = binding.get('camera_segments') or []
    current_frames = []
    previous_frames = []
    visual_context = {'actual_media_facts': actual, 'previous_available': bool(previous),
                      'cut_context': cut_context(previous, source)}
    from . import coverage_fix
    action_target = coverage_fix.target(source) if sampled_cuts else None
    if action_target:
        visual_context['requested_key_action']=action_target
    if authority is not None:
        visual_context['visual_reference_authority']=authority
        visual_context['film_visual_style']=authority.get('film_visual_style')
    if sampled_cuts:
        visual_context['cut_context']['current'].pop('camera')
        visual_context['requested_coverage_in_order'] = [
            {field: shot[field] for field in ('camera','opening','action','closing','cut_on','reveal') if field in shot}
            for shot in cut_targets]
        cut_guide = '''
For CURRENT, first locate every independently visible hard cut by its two adjacent
media sample frame numbers. Describe the visible subject, framing and action on each
side before consulting requested coverage. A pan, push, focus change, fade, flash
or moving foreground occlusion is not a hard cut. If samples cannot distinguish the
two, return unknown. Then compare observed setups and progression with the requested
order, paying attention to what the audience can now see, identity, eyelines, motion
phase, handedness and prop ownership. Respect a visibly re-established axis or
intentional time jump. For a continuous take, report any actually visible surprise cut.
Return cut_observation:{status:"observed|unknown",summary,
cuts:[{before_frame,after_frame,before_view,after_view,
coverage:"match|mismatch|unknown",continuity:"match|mismatch|unknown"}]}.
Use [] when the samples support a continuous take. Use actual sample IDs, never target seconds.'''
    else:
        cut_guide = '''
For CURRENT only, also return cut_observation:{status:"observed|unknown",summary,
cuts:[{time_s,observation}]}. Include all independently visible hard cuts, with the actual framing
before/after and approximate time. Use an empty cuts list when you actually saw only one
continuous angle, with supporting visual summary. Camera moves, reframing and subject motion
are not hard cuts. Return unknown if sampling leaves the continuity uncertain.''' if cut_targets else ''
    try:
        visual=[]
        for label,item in ([('previous',previous)] if previous else [])+[('current',candidate)]:
            frames=visual_frames(agent.config,agent.s.run,item['receipt'],f'completion_{cid}_{take}_{label}')
            if sampled_cuts and label == 'previous':
                previous_frames = [f['frame_index'] for f in frames['frames']]
            if sampled_cuts and label == 'current':
                current_frames = [f['frame_index'] for f in frames['frames']]
            for f in frames['frames']:
                label_text = f'{label} actual silent frame at {f["time_s"]:.3f}s'
                if sampled_cuts:
                    label_text += f' (frame {f["frame_index"]})'
                visual.append({'path':f['path'],'label':label_text})
        v=agent.artifact(name+'/visual',lambda:agent.advisory(name+'/visual',
            '''Observe complete sampled previous/current silent video sequences at 4fps.
Keep previous-only cuts and the previous-to-current join OUT of cut_observation.cuts.
Use only adjacent CURRENT sample indices for internal cuts. Separately flag unexpected
reversals of screen position at the join. Check through the last frame for a repeated
approach or reset even after a visible stop. State the actual frames of any recurrence.
The cut_context describes intended coverage. Compare identity only for a person expected
in both shots. A planned change of viewpoint, featured actor or location alone is not a defect.
Check whether the new view fits its own target, and report contradictions in shared landmarks,
costume or prop state only when visibly grounded. Treat missing comparable evidence as unknown.
Assess only visible identity, scene continuity and visual quality. No audio/mouth verdict,
no defect merely because unsampled frames cannot be ruled out. Describe actual visible actions, completed results, age/wardrobe and object states in chronological order with time spans in observed_events.
Preserve uncertainty about unsampled actions. Do not infer an expected result, age or identity from a target;
report concrete visible discontinuities and repeated actions so the director can compare them with source obligations.
Return {status:"observed|unknown",
observed_events:[],checks:{identity_continuity:{status:"clear|defect|unknown",observation,time_s},
scene_continuity:{status,observation,time_s},visual_quality:{status,observation,time_s}},
findings:[{category,severity:"major|minor|uncertain",observation,time_s}]}.
Do not invent facts from a reference or target. Actual content observations only.''' + cut_guide + (coverage_fix.evidence_guide(source) if action_target else '')
                + (VISUAL_REFERENCE_GUIDE if anchored_review else ''),
            visual_context,provider='doubao',media=visual+identity_images,max_tokens=3500))
    except Unavailable as exc:
        agent.s.warning(name+'/visual',exc);v={'status':'unknown','reason':str(exc)}
    blind=None
    if source.get('dialogue') or strict:
        try:
            blind=agent.media.transcribe(receipt['audio_path'],f'{cid}_{take}_literal_export',detect_language=True) if strict else agent.media.transcribe(receipt['audio_path'],f'{cid}_{take}_export')
        except Unavailable as exc:
            agent.s.warning(name+'/blind_asr',exc);blind={'status':'failed','reason':str(exc),'target_dialogue_supplied':False}
    media=[{'path':receipt['path'],'label':'CURRENT complete actual video'},
        {'path':receipt['audio_path'],'label':'CURRENT native WAV, the SAME soundtrack, not another event'}]
    av=agent.artifact(name+'/audiovisual',lambda:agent.advisory(name+'/audiovisual',
        '''Watch the full current video and listen to its same native WAV. Independently
transcribe actual speech before comparing with the target, which is an expectation only.
Listen from the first frame through every pause and the final tail. In heard_text retain false starts,
unassigned utterances and foreign words verbatim in order. Never translate or normalize to the script.
Do not fill unspoken words from the script or forced alignment. Distinguish clear speech
from complete speech, natural pace from rushing, and actual final syllable from a cut tail.
ASR text differences alone are not audible defects. Only report actually observable issues.
Check mouth, visible/offscreen source, sound-event alignment and unexpected music.
No lexical speech: completeness/naturalness/ending/lip_sync may be not_applicable;
nonverbal voice still needs source binding and actual vocal/action alignment.
Offscreen scripted speech: lip_sync may be not_applicable with an actual observation
that no speaking mouth is visible; speech completeness/ending/source binding still apply.
Return {status:"observed|unknown",observed_events:[],heard_text,checks:{
speech_completeness:{status:"clear|defect|unknown|not_applicable",observation,time_s},
dialogue_naturalness:{status,observation,time_s},sentence_ending:{status,observation,time_s},
source_binding:{status,observation,time_s},lip_sync:{status,observation,time_s},
sound_event_alignment:{status,observation,time_s},audio_quality:{status,observation,time_s},
unexpected_music:{status,observation,time_s}},findings:[{category,severity,observation,time_s}]}.
No mandatory ASR discrepancy enum. Missing observations remain unknown; do not invent PASS.''' + (dialogue_integrity.REVIEW_GUIDE + sound_stage.OBSERVE if strict else ''),
        {'target_only':source,'actual_media_facts':actual,
         'sound_policy':{**agent.config.get('editing_policy',{}),**sound_stage.context(candidate,agent.config)},
         **({'required_spoken_language':__import__('lite.task_parameters',fromlist=['language']).language(agent.config),
             'speech_policy':'scripted_only' if source.get('dialogue') else 'no_lexical_speech',
             'visual_instructions_are_never_spoken':True} if strict else {})},provider='gemini',media=media,max_tokens=4500))
    required_visual=visual_requirements(previous,source)
    panel={'visual':normalize('visual',v,required_visual,
                              optional=tuple(name for name in VISUAL if name not in required_visual)),
           'audiovisual':normalize('audiovisual',av,AV+dialogue_integrity.CHECKS if strict else AV)}
    findings=panel['visual']['findings']+panel['audiovisual']['findings']
    actual_cuts = None
    if sampled_cuts:
        actual_cuts, cut_findings = clip_structure.sampled_cut_review(
            coverage_fix.current_only(_dict(v).get('cut_observation'), previous_frames, current_frames),
            cut_targets, current_frames, float(receipt['fps']))
        actual_cuts,cut_findings=coverage_fix.grounded_cuts(agent.config,receipt,cut_targets,actual_cuts,cut_findings)
        panel['visual']['cut_observation'] = actual_cuts
        findings.extend(cut_findings)
    elif cut_targets:
        findings.extend(clip_structure.review_findings(_dict(v), cut_targets))
        panel['visual']['cut_observation'] = deepcopy(_dict(v).get('cut_observation'))
    if action_target:
        action_check,issues=coverage_fix.assess(v,current_frames,source)
        action_check,issues=coverage_fix.challenge_stop(agent.config, receipt, source, action_check, issues)
        panel['visual']['action_evidence']=action_check
        findings.extend(issues)
    visual_reference_checks = None
    if authority is not None:
        anchored_findings,visual_reference_checks=_visual_reference_findings(v,authority)
        findings.extend(anchored_findings)
    av=_dict(av)
    if strict:
        findings.extend(dialogue_integrity.camera_timing_findings(
            source, binding, blind, av, receipt['audio_sha256'], actual_cuts=actual_cuts))
    # N/A cannot hide expected speech; this is a retained quality issue, not an exit.
    if source.get('dialogue'):
        if not isinstance(av.get('heard_text'),str) or not av['heard_text'].strip():
            findings.append({'id':'speech:missing_actual_transcript','category':'speech_completeness','severity':'uncertain','state':'open','kind':'review_uncertain','observation':'Target words are present but independently heard speech was not provided.'})
        if not isinstance(blind,dict) or not blind.get('audio_sha256') or blind.get('target_dialogue_supplied') is not False:
            findings.append({'id':'speech:blind_asr_missing','category':'speech_completeness','severity':'uncertain','state':'open','kind':'review_uncertain','observation':'Independent target-free CPU transcript is unavailable; no PASS inferred.'})
        for category in ('speech_completeness','dialogue_naturalness','sentence_ending','source_binding','lip_sync',*dialogue_integrity.CHECKS):
            check=_dict(panel['audiovisual']['checks'].get(category))
            if check.get('status')=='not_applicable' and not (category=='lip_sync' and _offscreen_lip_na(source,check)):
                findings.append({'id':'speech:unsupported_na:'+category,'category':category,'role':'audiovisual',
                    'severity':'uncertain','state':'open','kind':'review_uncertain',
                    'observation':'Scripted speech cannot be exempted without actual speech evidence.'})
    voice=None;voice_authority=None
    if source.get('dialogue'):
        cast=agent.config['generation_contract']['cast'];catalog={r['id']:r for r in agent.catalog()}
        voices=[r for role,spec in cast.items() if (r:=catalog.get(spec.get('voice_asset_id')))
            and Path(r.get('path','')).is_file() and r.get('speaker')==role and r.get('track_type') in ('synthetic_voice','isolated_voice') and sha(r['path'])==r['sha256']]
        voices.sort(key=lambda r:r['sha256']);labels={r['id']:f'REF_{i+1}' for i,r in enumerate(voices)}
        spans=voice_activity_hint(blind,receipt['seconds'])
        multiple=len({line.get('speaker') for line in source['dialogue']})>1
        voice=agent.artifact(name+'/voice_identity',lambda:agent.advisory(name+'/voice_identity',
            '''Audio-only blind contrastive voice observation. CURRENT is actual audio;
neutral REF samples carry no role names, target text or video. For each actual spoken
utterance identify the matching timbre REF label or none/unknown/mixed. Compare texture,
resonance, pitch behavior and articulation, never infer identity from age/gender or words.
Listen to CURRENT through its final seconds including quieter replies. Quote heard_text verbatim in the spoken language for each complete turn. Join fragments separated by a pause within a sentence. Never treat VAD boundaries as speaker turns. Timestamp each turn on CURRENT, not the references.
Return {status:"observed|unknown",utterances:[{heard_text,match,status:"clear|defect|unknown",observation,
contrastive_observation,start_s,end_s}]}. Use CURRENT's own clock in seconds. Detected activity ranges are approximate, may split a
sentence or miss quiet sounds, and never identify a speaker. Check the audible words and
pauses before assigning each span. If identity or timing is unsupported, report unknown.''',
            {'reference_labels':list(labels.values()),'actual_seconds':receipt['seconds'],'detected_activity_seconds':[] if multiple else spans},provider='gemini',
            media=[{'path':receipt['audio_path'],'label':'CURRENT actual audio'}]+
                  [{'path':r['path'],'label':labels[r['id']]+' neutral isolated reference'} for r in voices],max_tokens=3000))
        voice=_dict(voice)
        voice_authority=voice_reference_authority(source,cast,voices,labels,receipt['audio_sha256'],
            _dict(candidate.get('binding_contract')).get('speaking_bindings',[]))
        unaligned=turn_alignment(voice,source,blind,voice_authority,receipt['seconds'])
        findings.extend(voice_identity_findings(voice,voice_authority,unaligned=unaligned))
        findings.extend(timing_gaps(voice,spans))
    refs={f['id']:f for f in findings}
    for role,p in panel.items():
        refs.update(timed_observations(role,p,receipt.get('seconds')))
        refs.update({f'{role}:observation:{i+1}':{'role':role,'observation':ob,'evidence_status':p['status']}
            for i,ob in enumerate(p['observed_events']) if isinstance(ob,str) and ob.strip()})
        for category,item in p['checks'].items():
            if _grounded(item) and item.get('status') in ('clear','defect','not_applicable'):
                refs.setdefault(f'{role}:check:{category}',{**deepcopy(item),'role':role,'category':category,
                    'evidence_status':p['status']})
    decision=agent.artifact(name+'/director',lambda:agent.advisory(name+'/director',
        '''Use observer responsibilities: visual continuity/identity from visual,
mouth/audio/speech from audiovisual, voice identity from the blind contrastive report.
A speech:voice_alignment finding marks a turn that cannot be attributed. Do not infer a mismatch or recommend a voice change based on that turn.
The host_voice_reference_authority table is the only REF-to-asset/SHA mapping.
REF numbers are sorted by submitted audio SHA, NOT role names or voice_r1/r2/r3 IDs.
A same-person render variant does not rename the canonical neutral REF samples.
Never reinterpret that mapping, clear a retained blind mismatch by a naming guess,
or make a new voice-identity judgment. Describe non-voice narrative evidence separately.
Return {reason,revision_plan:{caption_changes,reference_changes,duration_changes},
additional_findings:[{category,severity:"major|minor|uncertain",observation,time_s,evidence_refs:[]}],
narrative_observation:{status:"observed|unknown",observed_progress,remaining_target,evidence_refs:[]}}.
Assess target actions/causality using actual cited observations; source/caption is not
proof an action occurred. No accept/revise vote, no finding disposition protocol,
no investigations or asset changes. Never invent actual duration, frames or observations.
Optional narrative_observation: describe only actual observed progress with observer
evidence IDs. remaining_target is an unmet expectation, never proof of occurrence.
Use the exact supplied evidence_catalog keys for findings. Do not invent span IDs. When
one shot must cover distinct departures and a later meeting, compare the last observed location
and direction with the target. A visible reversal or a wrong destination is different from an
unobserved brief event. Report conflicts as uncertainty. Recommendations do not rewrite original evidence.''',
        {'source_target_only':source,'opinions':panel,'voice_identity':voice,'findings':findings,
         'evidence_catalog':refs,'actual_media_facts':actual,
         'voice_reference_authority':voice_authority},max_tokens=3500))
    decision,decision_audit=evidence_policy.checked_decision(_dict(decision),actual)
    decision,voice_audit=guard_voice_decision(decision,voice_authority)
    decision_audit.extend(voice_audit)
    for i,f in enumerate(_rows(decision.get('additional_findings'))):
        if not isinstance(f,dict) or not f.get('observation'):
            continue
        citations=_rows(f.get('evidence_refs'));grounded=bool(citations) and all(x in refs for x in citations if isinstance(x,str)) and all(isinstance(x,str) for x in citations)
        findings.append({**deepcopy(f),'id':f'director:additional:{i+1}','state':'open',
            'kind':'observed_content_defect' if grounded else 'review_uncertain',
            'severity':f.get('severity','uncertain') if grounded else 'uncertain'})
    if decision.get('advisory_unavailable') or not decision.get('reason'):
        findings.append({'id':'director:unavailable','severity':'uncertain','state':'open','kind':'review_uncertain',
            'observation':'Known director report failure retained; no content PASS inferred.'})
    narrative=_dict(decision.get('narrative_observation'));citations=_rows(narrative.get('evidence_refs'))
    progress=narrative.get('observed_progress')
    grounded=(narrative.get('status')=='observed' and isinstance(progress,str) and bool(progress.strip())
        and bool(citations) and all(isinstance(ref,str) and ref in refs
            and refs[ref].get('kind')!='review_uncertain'
            and refs[ref].get('evidence_status')!='unknown' for ref in citations))
    narrative_view={'status':'observed' if grounded else 'unknown',
        'observed_progress':progress[:2000] if grounded else None,
        'remaining_target':str(narrative.get('remaining_target') or '')[:2000],
        'remaining_target_is_expectation_only':True,
        'evidence_refs':citations if grounded else [],'new_model_calls':0}
    value={'completion_review_version':VERSION,'review_system':'feedback','observation_protocol':protocol if sampled_cuts or anchored_review else OBSERVATION_PROTOCOL,
        'opinions':panel,'findings':findings,'issue_ledger':findings,'scores':{},
        'observed_events':panel['visual']['observed_events']+panel['audiovisual']['observed_events'],
        'decision_audit':decision_audit,'voice_identity':voice,'voice_reference_authority':voice_authority,
        'blind_asr':blind,'audiovisual_transcript_blind_to_asr':True,'actual_media_facts':actual,
        'feedback_decision':decision,'repair_suggestions':decision.get('revision_plan',{}),
        'evidence_catalog':refs,'media_sha256':receipt['sha256'],'audio_sha256':receipt['audio_sha256'],
        'narrative_observation':narrative_view,
        'no_cross_role_votes_or_report_reconciliation':True,'content_acceptance_not_progress_gate':True}
    if visual_reference_checks is not None:
        value['visual_reference_checks']=visual_reference_checks
    write(agent.s.run/'review_media'/cid/str(take)/'completion_review.json',value)
    return value
