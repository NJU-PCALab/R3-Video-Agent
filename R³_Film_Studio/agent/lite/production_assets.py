"""Observe actual reference pixels and enforce shot-specific visible states before H3."""
from copy import deepcopy
import re
from pathlib import Path

from . import shot_policy

from . import asset_permissions, film_style
from .storage import Pending, key, read, sha, write

VERSION = 'observed_reference_states'
TEXT_FIELDS = ('present', 'absent', 'holding')
DETAILS = ('people', 'objects', 'holding')


CORE_PROOF = 'held_fruit_core_proof'


def _held_core_contract(rule):
    """Only explicit singular fruit cores need this small, non-story-specific guard."""
    holding = rule.get('holding', [])
    matches = []
    for target in holding:
        found = re.search(r'\b(pear|apple|fruit)\s+core\b|梨核|苹果核', target, re.I)
        if not found:
            continue
        # Do not silently change a declared multi-object requirement to one item.
        if re.search(r'\b(?:two|three|pair|several|multiple)\b|[23]\s|两个|多个', target, re.I):
            return None
        fruit = (found.group(1) or ('apple' if '苹果' in found.group() else 'pear')).lower()
        matches.append((target, fruit))
    if len(matches) != 1:
        return None
    target, fruit = matches[0]
    sides = re.findall(r'\b(left|right)\s+hand\b', target, re.I)
    side = sides[0].lower() if len(set(x.lower() for x in sides)) == 1 else None
    one_hand = not re.search(r'\bboth hands\b|\btwo hands\b|双手', target, re.I)
    sole_item = len(holding) == 1 and not re.search(r'\b(?:and|alongside|together with)\b|以及|另', target, re.I)
    return {'version': CORE_PROOF, 'object': fruit + ' core', 'source_requirement': target,
            'count': 1, 'hand': side, 'one_hand': bool(one_hand),
            'other_hand_empty': bool(one_hand and sole_item),
            'state': 'eaten central fruit core with most flesh removed; not an intact or half fruit',
            'scale': 'natural small hand-held core; show finger-relative size without enlarging it'}


def _core_conflicts(facts, contract):
    """Contradictory positive inventory cannot be hidden by a generic accept label."""
    fruit = re.escape(contract['object'].split()[0])
    patterns = [r'\b(?:whole|intact|unprocessed|uneaten|unbitten)\s+(?:[a-z-]+\s+){0,3}' + fruit + r's?\b',
                r'\b(?:two|2|a pair of)\s+(?:(?:whole|intact|yellow|green|small|eaten)\s+){0,3}' + fruit + r'(?:s| cores?)\b',
                r'\b' + fruit + r'\s+cores?\s+in\s+(?:each|both)\s+hands?\b']
    conflicts = []
    # Background fruit does not contradict a correctly held core. For a standalone
    # object image there are no people and its object inventory is the subject.
    observations = list(facts.get('holding', []))
    if not facts.get('people'):
        observations += facts.get('objects', [])
    for text in observations:
        if re.search(r'\b(?:unclear|uncertain|possibly|cannot tell|may be)\b', text, re.I):
            continue
        for pattern in patterns:
            for match in re.finditer(pattern, text, re.I):
                prefix = text[max(0, match.start()-40):match.start()]
                if re.search(r'\b(?:no|not|without|rather than|instead of)\s+(?:(?:holding|a|an|any|the)\s+)*$', prefix, re.I):
                    continue
                conflicts.append('Held-object inventory contradicts ' + contract['object'] + ': ' + text)
                break
    return list(dict.fromkeys(conflicts))


def _held_core_review(review, rule, facts):
    contract = _held_core_contract(rule)
    if not contract:
        return review
    result = deepcopy(review)
    checks = review.get('held_object_checks', {})
    checks = checks if isinstance(checks, dict) else {}
    required = ['taxonomy', 'count', 'scale']
    if contract['hand']:
        required.append('hand_assignment')
    if contract['other_hand_empty']:
        required.append('other_hand')
    missing, defects = [], _core_conflicts(facts, contract)
    for field in required:
        item = checks.get(field)
        if (not isinstance(item, dict) or item.get('status') not in ('clear', 'defect', 'unknown')
                or not isinstance(item.get('evidence'), str) or not item['evidence'].strip()
                or item.get('status') == 'unknown'):
            missing.append(field)
        elif item['status'] == 'defect':
            defects.append(field + ': ' + item['evidence'])
    if defects:
        result['verdict'] = 'repair'
        result['violations'] = list(dict.fromkeys(result['violations'] + defects))
    elif missing and result['verdict'] == 'accept':
        result['verdict'] = 'uncertain'
    result['held_object_proof'] = {'version': CORE_PROOF, 'contract': contract,
        'missing_checks': missing, 'inventory_conflicts': _core_conflicts(facts, contract),
        'raw_review': deepcopy(review), 'content_rejudged_as_pass': False}
    return result


def _repair_prompt(rule, framing='', review=None, *, object_reference=False):
    """Shared bounded edit target; the caller still owns the original attempt quota."""
    import json
    contract = _held_core_contract(rule)
    prompt = ('Create a single photographic reference for the specified state. Keep identity, age, clothing, '
              'design and lighting of the parent. Change only what is needed to meet the requirements. '
              'Show one continuous composition with no text, no inset, no collage. Requirements: '
              + json.dumps(rule, ensure_ascii=False) + '.' + framing)
    if contract:
        prompt += (' Localize the change to the required held object and necessary finger grip. Replace any wrong '
                   'fruit silhouette completely; preserving identity does not mean preserving a wrong prop. Show '
                   'ONE ' + contract['object'] + ': the narrow irregular central remainder after eating, with most '
                   'flesh removed and visible eaten edges. It must not be a whole intact fruit, a half fruit, a '
                   'large fruit wedge, or duplicated fruit. Keep natural core-to-finger scale; tighten framing '
                   'to make this small object legible while retaining every explicitly required body region, '
                   'rather than enlarging the object.')
        if contract['one_hand']:
            prompt += ' Use only one holding hand; do not mirror the object into both open palms.'
        if contract['hand']:
            prompt += ' Use the explicitly required anatomical ' + contract['hand'] + ' hand.'
        if contract['other_hand_empty']:
            prompt += ' The other hand must remain naturally empty and visible.'
        if object_reference:
            prompt += (' The additional registered object image supplies only the exact core shape and texture; '
                       'the first image supplies person identity and clothing. Do not copy the object-image background.')
    if review:
        prompt += ' Correct these observed faults while following the requirements above: ' + json.dumps(
            review.get('violations') or [review.get('evidence', '')], ensure_ascii=False)
    return prompt


def _strings(value, field):
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise ValueError(field + ' must be a list of nonempty strings')
    return list(dict.fromkeys(x.strip() for x in value))


def requirements(clip):
    raw = clip.get('asset_requirements', {})
    screen = clip.get('screen_state', {})
    if not isinstance(raw, dict) or not isinstance(screen, dict):
        raise ValueError('asset_requirements and screen_state must be objects')
    blocked = set()
    for field in ('exclude_reference_ids', 'offscreen_only_asset_ids'):
        blocked.update(_strings(screen.get(field, []), field))
    global_absent = _strings(screen.get('absent', []), 'screen_state.absent')
    parsed = {}
    for ident, entry in raw.items():
        if not isinstance(ident, str) or not ident.strip() or not isinstance(entry, dict):
            raise ValueError('A shot state must name a registered image')
        if ident in blocked:
            raise ValueError('Shot both requires and excludes ' + ident)
        if set(entry) - set((*TEXT_FIELDS, 'empty_hands', 'view', 'location')):
            raise ValueError('Unknown image-state field for ' + ident)
        rule = {k: _strings(entry[k], k) for k in TEXT_FIELDS if k in entry and entry[k] != []}
        if 'empty_hands' in entry:
            if type(entry['empty_hands']) is not bool:
                raise ValueError('empty_hands must be a boolean')
            if entry['empty_hands']:
                rule['empty_hands'] = True
        for field in ('view', 'location'):
            if field in entry:
                if not isinstance(entry[field], str):
                    raise ValueError(field + ' must be a string')
                if entry[field].strip():
                    rule[field] = entry[field].strip()
        absent = list(dict.fromkeys(global_absent + rule.get('absent', [])))
        if absent:
            rule['absent'] = absent
        if set(rule.get('present', [])) & set(absent) or rule.get('empty_hands') and rule.get('holding'):
            raise ValueError('Image state has incompatible requirements for ' + ident)
        parsed[ident] = rule
    return parsed, blocked, global_absent


def _observation(value):
    if not isinstance(value, dict):
        raise ValueError('Image observation must be an object')
    for field in DETAILS:
        _strings(value.get(field), field)
    for field in ('view', 'location', 'description'):
        if not isinstance(value.get(field), str) or not value[field].strip():
            raise ValueError('Missing observed ' + field)
    return {k:value[k] for k in (*DETAILS, 'view', 'location', 'description')}


def _review(value):
    if isinstance(value,dict) and value.get('verdict') == 'reject':
        value = {**value,'verdict':'repair'}
    if not isinstance(value, dict) or value.get('verdict') not in ('accept', 'repair', 'uncertain'):
        raise ValueError('Image conformity verdict missing')
    if not isinstance(value.get('evidence'), str) or not value['evidence'].strip():
        raise ValueError('Image-state verdict needs evidence')
    _strings(value.get('violations'), 'violations')
    if (value['verdict']=='accept' and value['violations']) or (value['verdict']=='repair' and not value['violations']):
        raise ValueError('Inconsistent image-state verdict')
    return value


def _inventory(agent, ref, root):
    if sha(ref['path']) != ref['sha256']:
        raise Pending('Registered reference changed: '+ref['id'], status='needs_asset_repair')
    record = root/'inventory'/ref['sha256']/'observation.json'
    cached = read(record)
    if cached is not None:
        if cached.get('sha256') != ref['sha256'] or cached.get('version') != VERSION:
            raise Pending('Reference inventory signature differs', status='needs_asset_repair')
        _observation(cached['facts'])
        return cached
    facts = agent.models.json('production/inventory/'+ref['sha256'],
        'Inspect this single actual image with no shot target. Identify every visible person including infants and '
        'partially visible people, objects, what each person holds or carries and which hands are visible empty, '
        'the count, physical state and finger-relative scale of small held objects, physical setting and camera angle. Use plain English. Never infer an unseen person or object. Use "unclear" '
        'for a property that cannot be seen. Return JSON {people:[string],objects:[string],holding:[string],'
        'view:string,location:string,description:string}. The description must be a short literal visual description.',
        {},provider='doubao',media=[{'path':ref['path'],'label':'Reference under inspection'}],
        max_tokens=1200,validate=_observation)
    value = {'version':VERSION,'sha256':ref['sha256'],'path':ref['path'],'facts':facts}
    write(record,value)
    return value


def _conform(agent, ref, canonical, rule, facts):
    ident = key([VERSION,ref['sha256'],canonical['sha256'],rule])
    media = [{'path':ref['path'],'label':'Image to bind'}]
    if ref['sha256'] != canonical['sha256']:
        media.append({'path':canonical['path'],'label':'Original identity or setting only'})
    contract = _held_core_contract(rule)
    guidance = ''
    payload = {'requirements': rule, 'observed_inventory': facts}
    if contract:
        guidance = (' For the required eaten fruit core, inspect its actual visible taxonomy, exactly one object and '
                    'natural small finger-relative scale. Verify that a canonical person visibly holds the core with actual hand and finger contact. A core shown alone or lying nearby fails the holding requirement. A whole or half fruit is not a core. Do not accept two fruit '
                    'copies because the parent has two open palms. Check anatomical handedness only if specified. '
                    'Also return held_object_checks:{taxonomy:{status:"clear|defect|unknown",evidence:string},'
                    'count:{status,evidence},scale:{status,evidence},hand_assignment:{status,evidence},'
                    'other_hand:{status,evidence}}. Evidence must describe visible pixels, not restate the target. '
                    'If the object is too small, hidden or ambiguous, use unknown and do not accept. '
                    'Background fruit is allowed unless the source rule explicitly bans it.')
        payload['held_object_contract'] = contract
    style = film_style.for_agent(agent)
    if style:
        payload['film_visual_style'] = style
        guidance += film_style.IMAGE_REVIEW_GUIDE
    result = agent.models.json('production/state_review/'+ident,
        'Check the FIRST image directly against every listed requirement. The optional SECOND image only identifies '
        'the expected person, prop or setting; changing a held prop or companion is intentional. Reject a different '
        'identity or wardrobe. For empty hands both hands must be visible, unoccupied and sufficiently clear. '
        'If a banned object or person is in the image, even embedded in another person reference, reject it. '
        'Answer {verdict:"accept"|"repair"|"uncertain",evidence:"specific visible details",violations:[string]}. '
        'Accept only if every applicable check is visibly justified. Use uncertain for unobservable requirements.' + guidance,
        payload,provider='doubao',media=media,max_tokens=1500 if contract else 1000,validate=_review)
    if film_style.medium_conflicts(style, result.get('observed_medium')):
        result = {**result, 'verdict':'repair',
                  'violations':[*result['violations'], 'Reference image rendering medium conflicts with the film.']}
    return _held_core_review(result, rule, facts)



def _with_state(asset, image, original, facts, record):
    result = {**asset,'path':image['path'],'sha256':image['sha256'],'production_asset_state':str(record),
              'visual_state_description':facts['description'],'asset_state_source_sha256':original['sha256']}
    if asset.get('character_stage_authority') and image['sha256'] != original['sha256']:
        authority = asset['character_stage_authority']
        if authority.get('sha256') != original['sha256']:
            raise Pending('State variant does not descend from verified character stage',status='needs_asset_repair')
        result['character_stage_authority'] = {**authority,'sha256':image['sha256'],'parent_state_sha256':original['sha256']}
    return result


def shoulder_setup(clip, plan, asset_id, config):
    """A relational camera angle uses a rear portrait; its composition lives on the take."""
    cast = config.get('generation_contract', {}).get('cast', {})
    if not any(role.get('image_asset_id') == asset_id for role in cast.values()):
        return None
    if asset_id in config.get('industrial_production', {}).get('locked_asset_views', ()):
        return None
    view = clip.get('asset_requirements', {}).get(asset_id, {}).get('view', '')
    pattern = r'\bover[ -](?:the[ -])?shoulder\b|\bots\b|越肩|过肩'
    if not isinstance(view, str) or not re.search(pattern, view, re.I):
        return None
    # A new local camera direction or Replan supersedes yesterday's composition.
    direction = shot_policy.execution_direction(clip, plan) or {}
    camera = ' '.join(str(direction.get(k, '')) for k in ('opening', 'camera'))
    if not re.search(pattern, camera, re.I):
        return None
    return {'reference_view': 'rear or rear three-quarter view of this character',
            'requested_view': view, 'opening': direction.get('opening', ''), 'camera': direction.get('camera', '')}


def binding_record(root, ident, source_sha, rule):
    return root/'bindings'/key([VERSION, ident, source_sha, rule])/'manifest.json'


def _previous_images(record, asset, original_rule):
    value = read(record, attempts=1)
    if value is None:
        return []
    if (value.get('asset_id') != asset['id'] or value.get('source_sha256') != asset['sha256']
            or value.get('version') != VERSION or value.get('rule') != original_rule):
        raise Pending('Original reference binding signature differs', status='needs_asset_repair')
    rows = value['attempts']
    if not rows or len(rows) > 3 or rows[0]['sha256'] != asset['sha256']:
        raise Pending('Original reference image history differs', status='needs_asset_repair')
    for row in rows:
        if sha(row['path']) != row['sha256']:
            raise Pending('Original reference variant changed', status='needs_asset_repair')
    return rows


def _library_options(agent, asset, clip, plan):
    """Only reviewed views, the registered original, and previously selected variants of this same stage."""
    from . import drama
    view_file=asset.get('view_manifest')
    if not view_file or asset['id'] in agent.config.get('industrial_production', {}).get('locked_asset_views', ()):
        return
    view_file=Path(view_file).resolve()
    if view_file.parent.parent != (agent.s.run/'media/view_sets').resolve():
        raise Pending('View library is outside this run',status='needs_asset_repair')
    manifest=read(view_file,required=True)
    identity=asset['id']
    canonical=manifest['canonical_sha256']
    if manifest.get('id') != identity:
        raise Pending('View library belongs to another asset',status='needs_asset_repair')
    from .asset_lifecycle import usable_version
    registry=(agent.s.data.get('assets') or {}).get(identity,{})
    active=registry.get('active_reference_version')
    entries=[v for v in registry.get('versions',[]) if v.get('sha256')==canonical
             and (active is None or str(v.get('version'))==str(active))]
    original=usable_version({**registry,'versions':entries})
    if original is None:
        return
    valid_shas={manifest['panels'][v]['sha256'] for v in manifest['usable']}|{canonical}
    if asset['sha256'] not in valid_shas:
        raise Pending('Selected view does not belong to the active source',status='needs_asset_repair')
    base={k:v for k,v in asset.items() if k not in ('reference_view','requested_view','view_fallback',
          'production_asset_state','asset_state_source_sha256','visual_state_description','shot_camera_requirement','wardrobe_continuity_change')}
    base.update(path=original['path'],sha256=canonical,canonical_image_sha256=canonical)
    auth=asset.get('character_stage_authority')
    if auth:
        if auth['sha256']!=asset['sha256'] or (asset['sha256']!=canonical and auth.get('parent_view_sha256')!=canonical):
            raise Pending('View ancestry differs from the registered character stage',status='needs_asset_repair')
        base['character_stage_authority']={k:v for k,v in auth.items() if k not in ('parent_view_sha256','selected_view','parent_state_sha256')}
        base['character_stage_authority']['sha256']=canonical
    def panel(view):
        item={**base,**manifest['panels'][view],'reference_view':view}
        if auth:
            item['character_stage_authority']={**base['character_stage_authority'],'sha256':item['sha256'],
                                              'parent_view_sha256':canonical,'selected_view':view}
        return item
    declared=(plan.get('reference_views') or clip.get('reference_views') or {}).get(identity,'')
    kind=drama.kind_of(asset,agent.config)
    preferred=drama.choose_view(kind,declared) if kind and declared else None
    if preferred in manifest['usable']:
        yield 'requested_registered_view',panel(preferred)
    yield 'registered_original',base
    for selected in reversed(agent.s.data.get('selected',[])):
        cid=selected['clip']['id']
        prior=next((c for c in agent.s.data.get('candidates',{}).get(cid,[]) if c['take']==selected['take']),{})
        ref=next((v for v in prior.get('references',[]) if v['id']==identity
                  and v.get('view_manifest')==str(view_file) and v.get('reference_view')!='turnaround'),None)
        if ref and (ref.get('canonical_image_sha256')==canonical or ref.get('sha256')==canonical):
            yield 'previously_used_in_'+cid,{k:v for k,v in ref.items() if k not in ('shot_camera_requirement','wardrobe_continuity_change')}
            break
    for view in ('face','profile','front','back') if kind=='character' else ('wide','reverse','side','detail'):
        if view in manifest['usable']:
            yield 'registered_'+view,panel(view)


def _matching_library_image(agent, asset, rule, root, clip, plan):
    if not rule or not asset.get('view_manifest'):
        return None
    seen={asset['sha256']}
    for origin, other in _library_options(agent,asset,clip,plan):
        witness=other['sha256']
        if witness in seen:
            continue
        seen.add(witness)
        if len(seen)>6:
            break
        if sha(other['path']) != witness:
            raise Pending('Registered alternative image changed',status='needs_asset_repair')
        record=root/'library_bindings'/key([VERSION,asset['id'],asset['sha256'],witness,rule])/'manifest.json'
        value=read(record,attempts=1)
        if value is None:
            facts=_inventory(agent,other,root)['facts']
            review=_conform(agent,other,asset,rule,facts)
            accepted=review['verdict']=='accept'
            value={'version':VERSION,'asset_id':asset['id'],'source_sha256':asset['sha256'],'source_path':asset['path'],
                   'origin':origin,'view_manifest':asset['view_manifest'],'rule':rule,'alternative_sha256':witness,
                   'accepted':accepted,'review':review,'facts':facts}
            if accepted:
                value['selected']={'path':other['path'],'sha256':witness}
            write(record,value)
        if value['rule']!=rule or value['source_sha256']!=asset['sha256'] or value['alternative_sha256']!=witness:
            raise Pending('Registered alternative cache signature differs',status='needs_asset_repair')
        if value['accepted']:
            if _held_core_contract(rule) and _held_core_review(value['review'], rule, value['facts'])['verdict'] != 'accept':
                continue
            return {**other,'production_asset_state':str(record),'visual_state_description':value['facts']['description']}
    return None



def _registered_core_parent(agent, asset, rule, root, clip):
    """Reuse only a declared standalone prop whose actual inventory already shows the core."""
    contract = _held_core_contract(rule)
    if not contract or not callable(getattr(agent, 'catalog', None)):
        return None
    declared = {p['id'] for p in (agent.s.data.get('plan') or {}).get('assets', [])
                if p.get('role') == 'prop'} & set(clip.get('asset_ids', []))
    for ref in agent.catalog():
        if ref.get('id') not in declared or ref.get('kind') != 'image' or ref.get('sha256') == asset['sha256']:
            continue
        inventory = read(root/'inventory'/ref['sha256']/'observation.json')
        if not inventory or inventory.get('version') != VERSION or inventory.get('sha256') != ref['sha256']:
            continue
        facts = _observation(inventory['facts'])
        names = ' '.join(facts['objects'])
        if (facts['people'] or contract['object'] not in names.lower() or _core_conflicts(facts, contract)
                or re.search(r'\b(?:unclear|uncertain|possibly|cannot tell|may be)\b', names, re.I)):
            continue
        if sha(ref['path']) != ref['sha256']:
            raise Pending('Registered object reference changed',status='needs_asset_repair')
        return ref
    return None


def _edit_framing(agent, asset, rule, clip, plan):
    """Stage physical references from a reviewed full figure, independently of the film crop."""
    from . import drama

    words = ' '.join(rule.get('present', []) + rule.get('holding', []))
    needs_body = rule.get('empty_hands') or rule.get('holding') or re.search(
        r'\b(?:hands?|fingers?|wrists?|wristbands?|ankles?|boots?|shoes?|foot|feet)\b', words, re.I)
    if drama.kind_of(asset, agent.config) != 'character' or not needs_body:
        return [asset], ''

    desired = drama.choose_view('character', rule.get('view', 'front'))
    # The reviewed front/side/back panels are full figure. A rejected edited
    # image may contain malformed anatomy and can never become an edit parent.
    desired = desired if desired in ('profile', 'back') else 'front'
    originals = {label: ref for label, ref in _library_options(agent, asset, clip, plan)
                 if label in ('registered_original', 'registered_' + desired)}
    parent = originals.get('registered_' + desired, originals.get('registered_original', asset))
    if sha(parent['path']) != parent['sha256']:
        raise Pending('Reviewed physical reference source changed', status='needs_asset_repair')
    instruction = (
        ' Compose a new identity-consistent physical-state reference with natural, intact anatomy, '
        'keeping every required body region and prop inside the frame. Show both forearms, wrists and '
        'complete hands clearly for hand and wrist requirements. Respect anatomical left and right. '
        'The film shot can use tighter framing than this separate reference.')
    if re.search(r'(?:(?:hospital|patient)\s+)+(?:ID\s+)?wristband', words, re.I):
        instruction += ' Use a recognizable hospital ID band on the specified wrist with a small anonymous label or barcode.'
    object_parent = _registered_core_parent(agent, asset, rule, agent.s.run/'media/production_assets', clip)
    return ([parent, object_parent] if object_parent is not None else [parent]), instruction


class RejectedStateImage(Pending):
    """All authorized edits were reviewed and rejected for this shot."""

    def __init__(self, message, record):
        super().__init__(message, status='needs_asset_repair')
        self.record = record


def _bind_image(agent, asset, rule, root, original_rule=None, clip=None, plan=None):
    source_sha = asset['sha256']
    ident = key([VERSION,asset['id'],source_sha,rule])
    record = root/'bindings'/ident/'manifest.json'
    cache = read(record)
    if sha(asset['path']) != source_sha:
        raise Pending('Reference source SHA mismatch',status='needs_asset_repair')
    if cache is not None:
        if cache.get('source_sha256') != source_sha or cache.get('rule') != rule or cache.get('version') != VERSION:
            raise Pending('Cached reference state differs',status='needs_asset_repair')
        if not cache['accepted']:
            other = _matching_library_image(agent,asset,rule,root,clip or {},plan or {})
            if other is not None:
                return other
            from . import reference_orientation, wardrobe_continuity
            oriented=reference_orientation.attempt(agent,asset,rule,root,cache)
            if oriented is not None:
                return oriented
            reconciled=wardrobe_continuity.reconcile(agent,asset,rule,root,clip or {},plan or {})
            if reconciled is not None:
                return reconciled
            from . import binding_recovery
            repaired = binding_recovery.repair(agent,asset,rule,root,clip or {},plan or {},record,cache)
            if repaired is not None:
                return repaired
            raise RejectedStateImage(
                'Unresolved image state for '+asset['id']+': '+str(cache['attempts'][-1]['review']['violations']), record)
        if _held_core_contract(rule):
            proof = _held_core_review(cache['attempts'][-1]['review'], rule, cache['facts'])
            if proof['verdict'] != 'accept':
                from . import binding_recovery
                repaired = binding_recovery.repair(agent,asset,rule,root,clip or {},plan or {},record,cache)
                if repaired is not None:
                    return repaired
                from .asset_fallback import enabled
                if enabled(agent.config):
                    raise RejectedStateImage('Held object proof unavailable', record)
                raise Pending('Cached held object lacks required visible taxonomy/count/scale proof',status='needs_asset_repair')
        image = cache['selected']
        if sha(image['path']) != image['sha256']:
            raise Pending('Verified state image changed',status='needs_asset_repair')
        return _with_state(asset,image,asset,cache['facts'],record)
    attempts = []
    image = asset
    bound = {'version':VERSION,'asset_id':asset['id'],'source_sha256':source_sha,'source_path':asset['path'],'rule':rule,'attempts':attempts}
    previous = []
    if original_rule is not None:
        prior_record = binding_record(root, asset['id'], source_sha, original_rule)
        previous = _previous_images(prior_record, asset, original_rule)
        bound['original_rule'] = original_rule
        if previous:
            bound['prior_reference_history'] = str(prior_record)
    for attempt in range(3):
        if attempt < len(previous):
            image = {**asset, 'path': previous[attempt]['path'], 'sha256': previous[attempt]['sha256']}
        observed = _inventory(agent,image,root)
        facts = observed['facts']
        review = _conform(agent,image,asset,rule,facts) if rule else {
            'verdict':'accept','evidence':'Inventory recorded; no additional shot requirement.','violations':[]}
        attempts.append({'sha256':image['sha256'],'path':image['path'],'facts':facts,'review':review})
        if review['verdict'] == 'accept':
            write(record,{**bound,'accepted':True,'selected':{'path':image['path'],'sha256':image['sha256']},'facts':facts})
            return _with_state(asset,image,asset,facts,record)
        if attempt == 0 and not previous:
            other = _matching_library_image(agent,asset,rule,root,clip or {},plan or {})
            if other is not None:
                return other
        if attempt < 2 and attempt+1 >= len(previous):
            asset_permissions.assert_generation_allowed(agent.config,agent.s,asset,asset)
            parents,framing=_edit_framing(agent,asset,rule,clip or {},plan or {})
            prompt = _repair_prompt(rule,framing,review,object_reference=len(parents)>1)
            name = 'state_' + ident + '_v' + str(attempt + 1)
            corrected = agent.media.image(name, film_style.image_request_prompt(agent, name, prompt),
                                          parents=parents, seed=int(ident[:7],16)+attempt)
            image = {**asset,'path':corrected['path'],'sha256':corrected['sha256']}
    write(record,{**bound,'accepted':False})
    from . import reference_orientation, wardrobe_continuity
    oriented=reference_orientation.attempt(agent,asset,rule,root,bound)
    if oriented is not None:
        return oriented
    reconciled=wardrobe_continuity.reconcile(agent,asset,rule,root,clip or {},plan or {})
    if reconciled is not None:
        return reconciled
    from . import binding_recovery
    repaired = binding_recovery.repair(agent,asset,rule,root,clip or {},plan or {},record,{**bound,'accepted':False})
    if repaired is not None:
        return repaired
    raise RejectedStateImage(
        'Unresolved image state for '+asset['id']+': '+str(attempts[-1]['review']['violations']), record)


def named_objects(rule, references, plan_assets):
    """Translate registry keys used as nouns into inspectable objects, using the selected state."""
    descriptions={a['id']:a['description'].strip() for a in plan_assets if a.get('role')=='prop'
                  and isinstance(a.get('description'),str) and a['description'].strip()}
    for ref in references:
        if ref.get('kind')=='image' and ref.get('id') in descriptions:
            description=ref.get('visual_state_description') or ref.get('description')
            if isinstance(description,str) and description.strip():
                descriptions[ref['id']]=description.strip()
    return {k:[descriptions.get(item,item) for item in value] if k in TEXT_FIELDS else value for k,value in rule.items()}


def omitted_prop_label(ident,assets):
    """A physical relation needs a named subject even if no usable view survived."""
    for item in assets:
        if item.get('id')!=ident or item.get('role')!='prop':continue
        name=item.get('name')
        if isinstance(name,str) and re.fullmatch(r"[A-Za-z][a-zA-Z0-9 '\-]{1,70}",name):
            from .dialogue_integrity import silent_speech_cue
            if not silent_speech_cue(name):return name
    return None


def _hands_outside_portrait(holding):
    """A cropped identity portrait may show no hands and no conflicting props."""
    frame = r'(?:the )?frame'
    off_frame = (rf'(?:no hands (?:are )?visible(?: (?:in|within) {frame})?|'
                 rf'(?:(?:both|subject) )?hands (?:are )?(?:out of {frame}|outside {frame}|'
                 rf'not (?:shown|visible|present in {frame})))')
    no_props = (rf'no held (?:items|objects)(?: are)? (?:visible|observed|present)'
                rf'(?: (?:in|within) {frame})?')
    clauses = [part.strip().lower() for item in holding for part in re.split(r'[,;.]+', item)
               if part.strip()]
    return (any(re.fullmatch(off_frame, item) for item in clauses)
            and any(re.fullmatch(no_props, item) for item in clauses)
            and all(re.fullmatch(off_frame, item) or re.fullmatch(no_props, item) for item in clauses))


def _identity_only(agent, asset, rule, root, clip, plan):
    """Reuse a same-stage portrait with no visible held prop."""
    from . import drama

    from .asset_fallback import enabled
    managed = enabled(agent.config)
    if drama.kind_of(asset, agent.config) != 'character' or (rule.get('absent') and not managed):
        return None
    options = [('current_view', asset), *_library_options(agent, asset, clip, plan)]
    if managed:
        options.sort(key=lambda item: item[1].get('reference_view') != 'face')
    for _, option in options:
        inventory = read(root/'inventory'/option['sha256']/'observation.json', attempts=1)
        if inventory is None and managed:
            inventory = _inventory(agent,option,root)
        if not inventory or inventory.get('sha256') != option['sha256'] or inventory.get('version') != VERSION:
            continue
        facts = _observation(inventory['facts'])
        holding = facts['holding']
        if len(facts['people']) != 1:
            continue
        clear_face = (managed and option.get('reference_view') == 'face' and not holding
                      and not facts['objects'] and re.search(r'face|headshot|close.up',facts['view'],re.I))
        if not clear_face and not holding:
            continue
        if not (clear_face or _hands_outside_portrait(holding) or all(re.search(r'\b(?:empty|unoccupied|holds? nothing)\b', item, re.I)
                   and not re.search(r'\b(?:unclear|unknown|occluded|cannot see|holding|carr(?:ies|ying)|grasp(?:s|ing))\b|\bholds?\b(?! nothing)', item, re.I)
                   for item in holding)):
            continue
        if managed and rule.get('absent'):
            # Empty hands cannot establish that a forbidden object is out of frame.
            check = _conform(agent,option,asset,{'absent':rule['absent']},facts)
            if check.get('verdict') != 'accept':
                continue
        if sha(option['path']) != option['sha256']:
            raise Pending('Fallback character reference changed', status='needs_asset_repair')
        return option
    return None


def bind_assets(agent, references, clip, plan, *, fallbacks=None):
    """Inspect final single views. Preserve voices, order and stage identities on replay."""
    if not agent.config.get('production_assets_enabled'):
        return references
    try:
        rules, excluded, global_absent = requirements(clip)
    except ValueError as exc:
        raise Pending('Malformed source image-state requirements: '+str(exc),status='needs_asset_repair') from exc
    root = agent.s.run/'media'/'production_assets'
    visual_ids = {r['id'] for r in references if r.get('kind') == 'image'}
    from . import asset_fallback
    asset_fallback.project(agent,clip,references,rules,excluded,global_absent,fallbacks)
    missing = set(rules) - visual_ids
    if missing:
        raise Pending('Shot lacks required reference images: '+', '.join(sorted(missing)),status='needs_asset_repair')
    cast = (agent.config.get('generation_contract') or {}).get('cast') or {}
    visible = set(clip.get('visible_roles') or ()) if film_style.for_agent(agent) else set()
    stages = clip.get('character_stage_bindings') or {}
    visible_image_ids = set()
    for role in visible & cast.keys():
        spec = cast[role]
        visible_image_ids.add(spec.get('image_asset_id'))
        visible_image_ids.add((stages.get(role) or {}).get('image_asset_id'))
        visible_image_ids.update(alias.get('asset_id') for alias in spec.get('approved_image_aliases', []))
    result = []
    for ref in references:
        if ref['kind'] == 'image':
            if ref['id'] in excluded:
                continue
            rule = rules.get(ref['id'], {'absent':global_absent} if global_absent else {})
            rule = named_objects(rule, references, (agent.s.data.get('plan') or {}).get('assets', []))
            setup = shoulder_setup(clip, plan, ref['id'], agent.config)
            opts=agent.config.get('industrial_production') or {}
            if (agent.config.get('director_handoff') and not setup and ref.get('frame_index') is None
                    and not any(ref['id'] in opts.get(k,()) for k in ('locked_asset_states','locked_asset_views'))):
                from .shot_intent import split_motion
                from . import paired
                role=(ref.get('character_stage_authority') or {}).get('role')
                if role and paired.additional(clip,role,ref):
                    rule=paired.separate_blocking(agent,clip,ref,rule)
                rule,cues=split_motion(clip,rule)
                if cues:agent.s.event('still_and_motion',clip=clip.get('id'),asset=ref['id'],still=rule,motion=cues)
            original = ref
            try:
                if setup:
                    physical = {**rule, 'view': setup['reference_view']}
                    ref = {**_bind_image(agent, ref, physical, root, original_rule=rule, clip=clip, plan=plan),
                           'shot_camera_requirement': setup}
                else:
                    ref = _bind_image(agent, ref, rule, root, clip=clip, plan=plan)
                if ref.get('production_asset_state'):
                    from .shot_intent import align_reference
                    ref=align_reference(agent,ref,rule,root,clip,plan)
            except RejectedStateImage as exc:
                ref = original
                options = agent.config.get('industrial_production', {})
                if (fallbacks is None or ref.get('frame_index') is not None
                        or any(ref['id'] in options.get(key, ()) for key in ('locked_asset_states', 'locked_asset_views'))):
                    raise
                if asset_fallback.enabled(agent.config) and asset_fallback.locked(agent,ref['id']):
                    raise
                retained = _identity_only(agent, ref, rule, root, clip, plan)
                fallback = {'asset_id': ref['id'], 'mode': 'identity_only' if retained else 'omitted',
                            'selected_sha256': retained['sha256'] if retained else None,
                            'original_binding_sha256': sha(exc.record), 'requirements': deepcopy(rule)}
                if retained is None and agent.config.get('director_handoff'):
                    label=omitted_prop_label(ref['id'],(agent.s.data.get('plan') or {}).get('assets',[]))
                    if label:fallback['prop_name']=label
                    if asset_fallback.enabled(agent.config) and ref.get('role') in asset_fallback.SUPPORT:
                        cue = asset_fallback.visual_target(ref)
                        if cue:
                            fallback['requirements']['description'] = cue
                fallbacks.append(fallback)
                if retained is None:
                    if ref['id'] in visible_image_ids or (asset_fallback.enabled(agent.config)
                            and ref.get('role') in ('character','character_image','portrait')):
                        raise Pending('No verified same-identity reference for a visible actor: '+ref['id'],
                                      status='needs_asset_repair') from exc
                    continue
                ref = {**retained, 'image_state_fallback': True}
        result.append(ref)
    return result
