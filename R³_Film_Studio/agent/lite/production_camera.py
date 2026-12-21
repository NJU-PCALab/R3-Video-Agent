"""Route silent action shots and verify what survives in the delivered pictures."""
from __future__ import annotations
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from . import asset_permissions, dialogue_integrity, drama, film_style, shot_policy
from .storage import Pending, Unavailable, key, read, sha, write

TEMPLATE = ('How the reference pictures align with the target video — '
            '<Picture 1> (from [Shot 1]) aligns with the 0.00-second mark of the target video; '
            '<Picture 2> (from [Shot 1]) aligns with the {seconds:.2f}-second mark of the target video.')
FIRST_TEMPLATE = ('For the target video, at 0.00 seconds into the target video, '
                  '<Picture 1> (from [Shot 1]) is fully referenced.')
FIELDS = ('start_state', 'end_state', 'visible_process', 'sound')
ENDPOINT_ACTIONS = ('single_mechanism', 'endpoint_staging')
FRAMING_GUARD = 'source_framing'


def enabled(config):
    return config.get('industrial_camera') is True


def contract(clip):
    value = clip.get('camera_contract')
    if not isinstance(value,dict):
        return {}
    if value.get('action_type') not in ENDPOINT_ACTIONS or not (clip.get('_replan_direction') or clip.get('_replan_endpoints')):
        return value
    # Once R³ revises an action, its current states and movement are authoritative.
    # Old first/last plates carry the previous physical contract and need new review.
    current={**value}
    spec=clip.get('render_spec') or {}
    changes=spec if clip.get('_replan_direction') else clip['_replan_endpoints']
    for shot_key, contract_key, asset_key in (('opening','start_state','start_asset_id'),
                                               ('closing','end_state','end_asset_id'),
                                               ('action','visible_process',None)):
        if changes.get(shot_key):
            current[contract_key]=changes[shot_key]
            if asset_key:
                current.pop(asset_key,None)
    return current


def endpoint_mode(value):
    return value.get('endpoint_mode', 'first_last')


def frame_indices(value):
    mode = endpoint_mode(value)
    return (0,) if mode == 'first' else (0, -1) if mode == 'first_last' else ()


def route(clip, config):
    if not enabled(config):
        return None
    value = contract(clip)
    if value.get('action_type') not in ENDPOINT_ACTIONS or clip.get('dialogue'):
        return 'ref2va'
    # A face, a sight line or a position that matters gets cast-conditioned
    # photography. Two object endpoint plates cannot preserve those obligations.
    if (clip.get('character_stage_bindings') or clip.get('visible_roles')
            or clip.get('offscreen_voice_only_roles') or value.get('identity_or_blocking')
            or len(clip.get('camera_segments') or []) > 1):
        return 'ref2va'
    if clip.get('sound_asset_ids'):
        return 'ref2va'
    return 'fl2va'


def is_pair(refs):
    return is_anchored(refs) and len(refs) == 2


def is_anchored(refs):
    return (tuple(r.get('frame_index') for r in refs) in ((0,), (0, -1))
            and all(r.get('kind') == 'image' for r in refs))


def matches(clip, refs):
    return is_anchored(refs) and tuple(r.get('frame_index') for r in refs) == frame_indices(contract(clip))


def clean(value):
    if not isinstance(value, str) or not value.strip() or len(value)>2500:
        raise ValueError('State, visible process and foley must be concrete short English descriptions')
    if re.search(r'[\u3400-\u9fff]|<[^>]+>|\[(?:Shot|Audio)|\n\w+:',value,re.I):
        raise ValueError('Endpoint direction must be English, without generated markup')
    # A mechanical hum is diegetic foley; the shared silent-shot parser also
    # recognizes the unqualified word "hum" as a possible human vocalization.
    value=re.sub(r'\b(motor|engine|printer|machine|transformer|ventilation|fan)\s+hum(?:ming)?\b',
                 r'\1 whir',value,flags=re.I)
    text=dialogue_integrity.clean_silent_direction(value)
    if not text or dialogue_integrity.silent_speech_cue(text):
        raise ValueError('Endpoint direction contains a speaking cue')
    return text


def discover_contract(clip):
    """Fill an omitted decision for an unambiguous silent insert, from existing directions."""
    if clip.get('camera_contract') or route({**clip, 'camera_contract': {'action_type': 'endpoint_staging'}},
                                          {'industrial_camera': True}) != 'fl2va':
        return clip.get('camera_contract')
    direction = clip.get('render_spec') or {}
    start, action, end = (direction.get(k) for k in ('opening', 'action', 'closing'))
    if not all(isinstance(text, str) for text in (start, action, end)):
        return None
    physical_change = re.search(
        r'\b(?:feeds? (?:out|through)|flips? open|unfolds?|tip(?:s|ping)? (?:it )?(?:off|over)|'
        r'falls? (?:out|off|into)|sprouts?(?: from| through)?|'
        r'(?:screen|display|lamp|light) (?:lights? up|switches?|goes dark))\b', action, re.I)
    document = bool(clip.get('on_screen_text')) and re.search(r'\b(?:insert|close[- ]up|macro)\b',
                                                              str(direction.get('camera', '')), re.I)
    if not physical_change and not document:
        return None
    try:
        start, action, end = (clean(text) for text in (start, action, end))
    except ValueError:
        return None
    if start == end:
        return None
    return {'action_type': 'single_mechanism' if physical_change else 'endpoint_staging',
            'endpoint_mode': 'first_last' if physical_change else 'first',
            'start_state': start, 'end_state': end, 'visible_process': action,
            'sound': 'Subtle scene ambience and the sounds of the visible objects.',
            'reason': ('The insert describes a concrete state change.' if physical_change else
                       'The close insert depends on the existing document layout.')}


def qualify_contract(clip):
    """Admit the director's endpoint intent without silently changing already bound takes."""
    value = discover_contract(clip)
    direction = clip.get('render_spec') or {}
    if not isinstance(value, dict) or value.get('action_type') not in ENDPOINT_ACTIONS:
        return value
    framing = _source_framing(clip)
    if not framing:
        return value
    result = {**value, 'framing_guard': FRAMING_GUARD}
    process = str(value.get('visible_process', ''))
    end = str(value.get('end_state', ''))
    same_state = (end.strip().casefold() == str(value.get('start_state', '')).strip().casefold()
                  or re.search(r'\b(?:same|unchanged)\b[^.]{0,36}\b(?:position|state|composition|layout)\b',end,re.I))
    static_hold = re.search(r'\b(?:static|stationary) (?:hold|insert)|\bno (?:movement|motion)\b',process,re.I)
    changed = re.search(r'\b(?:sprout\w*|grow\w*|emerg\w*|unfold\w*|drift\w*|fall\w*|slide\w*|'
                        r'(?:opens?|closes?|breaks?|splits?|moves?|shifts?|vanishes?|appears?))\b',
                        process+' '+str(direction.get('action', '')), re.I)
    if (endpoint_mode(value) == 'first_last' and static_hold and same_state and not changed
            and not value.get('end_asset_id') and not value.get('end_text')):
        result.update(action_type='endpoint_staging', endpoint_mode='first',
                      endpoint_routing_reason='One opening plate is enough for a stationary insert with no distinct end state.')
    return result


def _source_framing(clip):
    try:
        return clean((clip.get('render_spec') or {}).get('camera'))
    except ValueError:
        return ''


def _framing_observed(review, stage):
    row = (review.get('framing_observations') or {})
    if not isinstance(row, dict) or review.get(stage+'_framing_matches') is not True:
        return False
    evidence = row.get(stage) or row.get(stage+'_composition')
    return isinstance(evidence, str) and bool(evidence.strip())


def previous_anchor(agent, clip, value, folder):
    """Extract the final *selected presentation* frame when both plans share a state."""
    if value.get('start_source') != 'previous' or not agent.s.data.get('selected'):
        return None
    row = agent.s.data['selected'][-1]
    earlier, receipt = row['clip'], row['receipt']
    scene = clip.get('scene_id') or clip.get('scene')
    if not (scene and scene == (earlier.get('scene_id') or earlier.get('scene'))
            and earlier.get('id') != clip.get('id') and row.get('quality', {}).get('ok') is True):
        return None
    prior_end = earlier.get('exit_state') or (earlier.get('render_spec') or {}).get('closing')
    normalize = lambda text: re.sub(r'[^\w]+', ' ', str(text or '').casefold()).strip()
    if not normalize(prior_end) or normalize(prior_end) != normalize(value.get('start_state')):
        return None
    path = Path(receipt['path']).resolve()
    if agent.s.run.resolve() not in path.parents or sha(path) != receipt['sha256']:
        raise Pending('Previous endpoint source differs from its selection receipt', status='needs_asset_repair')
    if receipt.get('fps') != 24 or type(receipt.get('frames')) is not int or receipt['frames'] < 1:
        raise Pending('Previous endpoint has no certified presentation frame count', status='needs_asset_repair')
    provenance = {'clip_id': earlier['id'], 'viewing_sha256': receipt['sha256'],
                  'frame': receipt['frames']-1, 'take': row.get('take')}
    ident = key(provenance)
    anchor_folder = folder/ident
    saved = read(anchor_folder/'manifest.json', attempts=1)
    if saved is None:
        anchor_folder.mkdir(parents=True, exist_ok=True)
        anchor_file = anchor_folder/'last.png'
        with TemporaryDirectory(dir=anchor_folder) as staging:
            temp = Path(staging)/'last.png'
            agent.media.command([agent.media.ffmpeg, '-nostdin', '-v', 'error', '-threads', '1', '-i', path,
                '-vf', f"select=eq(n\\,{provenance['frame']})", '-frames:v', '1', '-threads', '1', temp])
            if not temp.is_file():
                raise Unavailable('Previous selected presentation did not decode its last frame')
            temp.replace(anchor_file)
        saved = {'id': 'endpoint_previous_'+ident, 'role': 'prop_state', 'kind': 'image',
                 'path': str(anchor_file), 'sha256': sha(anchor_file), 'previous_endpoint': provenance}
        write(anchor_folder/'manifest.json',saved)
    if saved.get('previous_endpoint') != provenance or sha(saved['path']) != saved['sha256']:
        raise Pending('Previously extracted last frame changed', status='needs_asset_repair')
    return saved


class RejectedEndpointImages(Pending):
    """Both bounded image attempts are final. No unknown worker result is recoverable here."""
    def __init__(self, manifest_file):
        super().__init__('Endpoint images did not establish the requested visible states; originals and reviews retained',
                         status='needs_asset_repair')
        self.manifest_file = manifest_file


def prepare_take(agent, refs, clip, plan):
    """Change the capture method only for an inferred, silent action with reviewed scene assets."""
    try:
        return clip, bind(agent, refs, clip, plan)
    except RejectedEndpointImages as rejected:
        values = contract(clip)
        protected = ('start_asset_id', 'end_asset_id', 'start_text', 'end_text', 'endpoint_mode')
        if (values.get('action_type') != 'single_mechanism' or values.get('framing_guard') != FRAMING_GUARD
                or any(values.get(k) for k in protected) or clip.get('on_screen_text')
                or values.get('start_source', 'generated') != 'generated'
                or not refs or not all(a.get('kind') == 'image' and a.get('review_status') == 'PASS'
                                       and a.get('frame_index') is None for a in refs)):
            raise
        # bind has checked every input SHA. Preserve the failed evidence, and
        # use the previously approved reference, never one of the rejected plates.
        proof = {'reason': 'rejected_generated_endpoint_pair', 'pair_id': rejected.manifest_file.parent.name,
                 'manifest_sha256': sha(rejected.manifest_file), 'original_contract': dict(values)}
        source = {**clip, 'camera_contract': {**values, 'action_type': 'reference_action'},
                  'endpoint_route_recovery': proof}
        return source, refs


def bind(agent, refs, clip, plan):
    selected_route = route(clip,agent.config)
    if selected_route != 'fl2va':
        visible = clip.get('visible_roles') or []
        ensemble = not clip.get('dialogue') and len(visible) > 1
        if selected_route and (ensemble or contract(clip).get('action_type') == 'identity_blocking'):
            people = {a['id'] for a in refs if drama.kind_of(a,agent.config)=='character'}
            for a in refs:
                observed = a.get('observed_people')
                if isinstance(observed, list):
                    people.update(v for v in observed if isinstance(v, str))
            if not people:
                raise Pending('Identity/blocking shot lacks a character or observed group reference',status='needs_asset_repair')
            cast = agent.config.get('generation_contract', {}).get('cast', {})
            stages = clip.get('character_stage_bindings') or {}
            for name in visible:
                if name not in cast:
                    continue
                stage = stages.get(name)
                image_id = (stage.get('image_asset_id') if isinstance(stage,dict) else None) or cast[name].get('image_asset_id')
                if image_id and name not in people and image_id not in people:
                    raise Pending('Ensemble shot lacks a registered view of '+name,status='needs_asset_repair')
        if selected_route == 'ref2va' and any(a.get('frame_index') is not None for a in refs):
            return [{k:v for k,v in a.items() if k!='frame_index'} for a in refs]
        return refs
    cast=agent.config.get('generation_contract',{}).get('cast',{})
    anchors={row.get('image_asset_id') for row in cast.values()}
    if any(r['id'] in anchors or drama.kind_of(r,agent.config)=='character' or r['kind']!='image' for r in refs):
        raise Pending('A mechanism plate cannot replace required people or audio; revise the source routing contract',
                      status='needs_binding_clarification')
    value=contract(clip)
    indices = frame_indices(value)
    if not indices or value.get('start_source','generated') not in ('generated','previous'):
        raise Pending('Invalid endpoint mode or requested source', status='needs_binding_clarification')
    first_only = indices == (0,)
    if first_only and value.get('end_asset_id'):
        raise Pending('A first-only take cannot carry an ending plate', status='needs_binding_clarification')
    try:
        states={k:clean(value.get(k)) for k in FIELDS}
    except ValueError as exc:
        raise Pending(str(exc),status='needs_binding_clarification') from exc
    guarded = value.get('framing_guard') == FRAMING_GUARD
    if guarded:
        framing = _source_framing(clip)
        if not framing:
            raise Pending('Endpoint framing is missing from the approved shot', status='needs_binding_clarification')
        states['framing'] = framing
    if not first_only and states['start_state']==states['end_state']:
        raise Pending('Two distinct mechanism states required',status='needs_binding_clarification')
    artwork = clip.get('on_screen_text') or []
    # Exact lettering remains in the image task, where it cannot become spoken material.
    proof_text = {side: value.get(side+'_text', []) for side in ('start', 'end')}
    if any(not isinstance(rows,list) or any(not isinstance(text,str) or text not in artwork for text in rows)
           for rows in proof_text.values()):
        raise Pending('Endpoint lettering must cite exact approved on-screen text', status='needs_binding_clarification')
    if first_only and proof_text['end']:
        raise Pending('A first-only take cannot verify a nonexistent ending plate', status='needs_binding_clarification')
    if any(proof_text.values()):
        states['endpoint_text'] = proof_text
    catalog={a['id']:a for a in agent.catalog()}
    ids=[value.get('start_asset_id')] if first_only else [value.get('start_asset_id'),value.get('end_asset_id')]
    if any(i is not None and (not isinstance(i,str) or i not in catalog or catalog[i].get('kind')!='image') for i in ids):
        raise Pending('Specified endpoint image is not in the available asset registry',status='needs_asset_repair')
    for a in list(refs)+[catalog[i] for i in ids if i]:
        if sha(a['path'])!=a['sha256']:
            raise Pending('Endpoint source bytes changed',status='needs_asset_repair')
    root=agent.s.run/'media'/'endpoint_pairs'
    previous = None if ids[0] else previous_anchor(agent,clip,value,root/'previous')
    if previous and not guarded:
        direction = shot_policy.execution_direction(clip,plan) or {}
        if direction.get('camera'):
            try:
                states['framing'] = clean(direction['camera'])
            except ValueError:
                previous = None
    identity = [states,[(a['id'],a['sha256']) for a in refs],[(i,catalog[i]['sha256']) if i else None for i in ids],
                agent.config.get('video_aspect_ratio')]
    classic = (not guarded and value.get('action_type') == 'single_mechanism' and 'endpoint_mode' not in value
               and previous is None and not any(proof_text.values()))
    if not classic:
        version = 'anchored_staging_full' if guarded else 'anchored_staging_basic'
        identity.append([version, endpoint_mode(value), (previous or {}).get('sha256'), value.get('action_type')])
    seedkey=key(identity)
    folder=root/seedkey
    manifest=read(folder/'manifest.json',attempts=1)
    recipe_file = folder/'plate_recipe.json'
    recipe = read(recipe_file, attempts=1)
    if guarded and recipe is None and manifest is None and not folder.exists() and not any(
            (agent.s.run/'media/images'/('endpoint_'+seedkey+'_'+stage)).exists() for stage in ('start','end')):
        recipe = {'version':'shot_scale'}
        write(recipe_file,recipe)
    fresh = recipe == {'version':'shot_scale'}
    for attempt in (1,2):
        if manifest is not None:
            break
        prior=read(folder/'attempt_1.json',attempts=1) if attempt==2 else None
        if prior and not prior['accepted'] and all(ids):
            manifest=prior
            break
        suffix='' if attempt==1 else '_2'
        feedback=(' Address the following observed errors: '+str(prior['review'].get('observations',[]))[:700]
                  if prior else '')
        def make(label, description, parents):
            spec={'role':'prop_state','id':'endpoint_'+seedkey+'_'+label+suffix}
            asset_permissions.assert_generation_allowed(agent.config,agent.s,spec)
            for parent in parents:
                asset_permissions.assert_generation_allowed(agent.config,agent.s,spec,parent)
            prompt=('A single live-action photographic '+label+' frame with the specified, stable framing. '
                    'Show only described objects and any explicitly required anonymous hand. No people, caption overlay '
                    'or montage. Keep geometry plausible. '+description+feedback)
            if fresh:
                # Observations describe failed pictures. Do not insert the other
                # frame's errors into this frame as positive visual instructions.
                prompt = ('Create one full-bleed photographic frame. Use this exact framing: '+framing+
                          '. No montage, labels or identifiable people. Show this physical state: '+description+
                          ('. Use the source only for location and materials; recompose at the requested scale.'
                           if label=='start' else '. Keep the first image as the composition.'))
                if prior:
                    side = 0 if label=='start' else 1
                    notes = prior['review'].get('observations')
                    if isinstance(notes,list) and len(notes)>side:
                        prompt += ' Prior rejected image (error evidence only): '+str(notes[side])[:360]
                    prompt += '. Required replacement state: '+description+'. Required framing: '+framing
            if proof_text[label]:
                prompt += (' Integrate this exact lettering into the described prop, with the specified placement, '
                           'legibility and perspective: '+repr(proof_text[label])+'.')
            elif not artwork:
                prompt += ' No unrelated text or lettering.'
            if guarded:
                prompt += ' Required camera scale, angle and composition: '+framing
            if label=='end':
                prompt+=' Edit only the specified visible state. Keep framing, background objects, illumination, scale and viewpoint consistent with the first input image.'
            if classic:
                # Keep the original request byte-for-byte so a half-prepared paid pair can resume.
                prompt=('A single live-action photographic still for the '+label+' frame of a locked mechanical insert. '
                        'No people, hands, readable lettering, captions or montage. One physical object, plausible geometry. '
                        +description+feedback)
                if label == 'end':
                    prompt+=' Edit only the visible mechanism state. Keep framing, objects, illumination, scale and viewpoint identical to the first input image.'
            prompt = film_style.image_request_prompt(agent, spec['id'], prompt)
            img=agent.media.image(spec['id'],prompt,parents=parents,seed=int(seedkey[:7],16)+2*(attempt-1)+(label=='end'))
            return {**spec,**img}
        start = (catalog[ids[0]] if ids[0] else
                 previous if attempt == 1 and previous else make('start',states['start_state'],refs[:3]))
        panels = [start]
        if not first_only:
            end = catalog[ids[1]] if ids[1] else make('end',states['end_state'],[start])
            if start['sha256']==end['sha256'] and not fresh:
                raise Pending('Both endpoint conditions contain the same image',status='needs_asset_repair')
            panels.append(end)
        guidance = (
            ('Inspect the supplied opening image and verify its actual visible layout and required opening state. '
             if first_only else
             'Inspect the opening and closing images in order. Verify both states and unchanged objects and camera. ') +
            'The object anchor must not add any identifiable cast member. '
            'If literal lettering was requested, transcribe the exact letters actually visible per panel in observed_artwork. '
            'Do not infer a state from the desired action. '
            'Return JSON {"opening_visible":bool,"closing_visible":bool,"same_geometry":bool,"artwork_verified":bool,'
            '"observed_artwork":{"start":[],"end":[]},"observations":[opening,closing if provided]}.')
        if guarded:
            guidance += (
                ' Check each panel independently against the approved camera framing before comparing panels. '
                'A wide picture fails a tight or macro frame even if the prop is recognizable or both images look alike. '
                'Compare the subject size, viewpoint and visible background with the specified camera. '
                'Also return opening_framing_matches, closing_framing_matches (when a last image exists), '
                'and framing_observations as an object with keys opening and closing and concrete text for each.')
        labels = ('First image','Last image')
        if classic:
            guidance = ('Inspect both images in provided order against the two specified states. Return JSON '
                        '{"opening_visible":bool,"closing_visible":bool,"same_geometry":bool,"observations":[opening,closing]}. '
                        'Accept only actual visible states, same object and camera. Be strict about closed/empty versus occupied. '
                        'Do not infer a state from the desired action.')
            labels = ('First image','Second image')
        style = film_style.for_agent(agent)
        if style:
            guidance += (' Also return observed_medium per image as an object with opening and '
                         'closing keys and values 2d, 3d, clay, stop_motion, graphic, live_action, mixed or unknown. '
                         'Inspect the actual panel, not the intended rendering medium.')
        review=agent.artifact('endpoint_pair_'+seedkey+suffix,lambda:agent.advisory('camera/endpoints/'+seedkey+suffix,
            guidance,{**states,'film_visual_style':style} if style else states,provider='doubao',max_tokens=1200,
            media=[{'path':a['path'],'label':label} for a,label in zip(panels,labels)]))
        notes=review.get('observations')
        required = ['opening_visible'] if first_only else ['opening_visible','closing_visible','same_geometry']
        observed_artwork = review.get('observed_artwork') or {}
        actual_text = (isinstance(observed_artwork, dict) and
                       all(not expected or (isinstance(observed_artwork.get(side), list) and
                           all(value in observed_artwork[side] for value in expected))
                           for side, expected in proof_text.items()))
        if any(proof_text.values()):
            required.append('artwork_verified')
        framing_stages = ('opening',) if first_only else ('opening', 'closing')
        framing_ok = not guarded or all(_framing_observed(review, stage) for stage in framing_stages)
        accepted = (framing_ok and (not any(proof_text.values()) or actual_text) and all(review.get(k) is True for k in required)
                    and isinstance(notes,list) and len(notes)>=len(panels))
        observed = review.get('observed_medium')
        if isinstance(observed, dict) and any(
                film_style.medium_conflicts(style, observed.get(side)) for side in framing_stages):
            accepted = False
        if not first_only and start['sha256']==end['sha256']:
            accepted=False
        item={'id':seedkey,'attempt':attempt,'states':states,'accepted':accepted,'review':review,'panels':panels,
              'start_source':'previous_selected_tail' if start is previous else 'registered' if ids[0] else 'generated'}
        write(folder/('attempt_'+str(attempt)+'.json'),item)
        if accepted or attempt==2 or all(ids):
            manifest=item
            write(folder/'manifest.json',manifest)
    if not manifest['accepted']:
        raise RejectedEndpointImages(folder/'manifest.json')
    if len(manifest['panels']) != len(indices):
        raise Pending('Stored endpoint set does not match its declared mode', status='needs_asset_repair')
    results=[]
    for a,index in zip(manifest['panels'],indices):
        if sha(a['path'])!=a['sha256']:
            raise Pending('Accepted endpoint file changed',status='needs_asset_repair')
        results.append({**a,'frame_index':index,'endpoint_pair':seedkey})
    return results


def caption(clip,refs,plan):
    if not matches(clip, refs):
        raise ValueError('FL2VA needs the declared ordered image endpoints')
    value=contract(clip)
    direction=shot_policy.execution_direction(clip,plan) or {}
    if value.get('framing_guard') == FRAMING_GUARD:
        # An admitted anchor and the text directing its shot must share camera scale and angle.
        direction=clip.get('render_spec') or direction
    from .binding_contract import direction_sentences
    camera = clean(direction['camera']) if isinstance(direction.get('camera'),str) else ''
    body = direction_sentences(clean(value['start_state']), camera,
                               clean(value['visible_process']), clean(value['end_state']))
    alignment = FIRST_TEMPLATE if endpoint_mode(value) == 'first' else TEMPLATE.format(seconds=clip['seconds'])
    return (alignment+
            '\n\nintegrated_multimodal_description: [Shot 1] '+body+
            '\n\noverall_soundscape: '+clean(value['sound'])+
            '\n\nnon_diegetic_music: N/A.')


def verify_binding(clip,refs,record,text):
    pairs=[[r.get('id'),r.get('frame_index'),r.get('sha256')] for r in refs]
    alignment = FIRST_TEMPLATE if endpoint_mode(contract(clip)) == 'first' else TEMPLATE.format(seconds=clip['seconds'])
    return (matches(clip,refs) and not clip.get('dialogue') and not record.get('speaking_bindings')
            and record.get('mechanical_endpoints')==pairs and
            text.startswith(alignment+'\n\nintegrated_multimodal_description: [Shot 1] ')
            and not re.search(r'<\s*/?\s*d\b',text,re.I) and
            not dialogue_integrity.silent_speech_cue(text.split('integrated_multimodal_description: ',1)[1]))


def picture(media,path,frame,filters=''):
    vf=(filters+',' if filters else '')+f'select=eq(n\\,{frame}),format=yuv420p'
    data=media.command([media.ffmpeg,'-nostdin','-v','error','-threads','1','-i',path,
        '-vf',vf,'-frames:v','1','-pix_fmt','yuv420p','-f','rawvideo','-'])
    if not data:
        raise Unavailable('Protected endpoint missing at decoded frame '+str(frame))
    return data


def end_evidence(media,native,source_frame,filters,view,view_frame):
    a=picture(media,native,source_frame,filters)
    b=picture(media,view,view_frame)
    if len(a)!=len(b):
        raise Unavailable('Endpoint geometry differs after presentation transform')
    from PIL import Image,ImageChops,ImageStat
    # Compare the actual decoded final images after the prescribed crop and
    # compression; keep their different byte identities in the receipt.
    chunk=1024*1024
    total=0
    for offset in range(0,len(a),chunk):
        size=min(chunk,len(a)-offset)
        left=Image.frombytes('L',(size,1),a[offset:offset+size])
        right=Image.frombytes('L',(size,1),b[offset:offset+size])
        total+=ImageStat.Stat(ImageChops.difference(left,right)).sum[0]
    mae=total/len(a)
    if mae>3.0:
        raise Unavailable('Protected native endpoint differs after presentation encoding')
    return {'native_frame':source_frame,'view_frame':view_frame,'native_presented_yuv_sha256':hashlib.sha256(a).hexdigest(),
            'view_yuv_sha256':hashlib.sha256(b).hexdigest(),'encoding_mae_8bit':mae}


def verify_master(media,selections,master):
    verified=[];before=0
    for row in selections:
        rec=row['receipt']
        for endpoint, proof in (('last',rec.get('protected_endpoint')),('first',rec.get('protected_first_endpoint'))):
            if not proof:
                continue
            index=before+proof['view_frame']
            if hashlib.sha256(picture(media,master,index)).hexdigest()!=proof['view_yuv_sha256']:
                raise Unavailable('Protected endpoint did not survive rough cut: '+row['clip']['id'])
            verified.append({'clip':row['clip']['id'],'endpoint':endpoint,'master_frame':index,'view_yuv_sha256':proof['view_yuv_sha256']})
        before+=rec['frames']
    return verified


def inspect_process(agent,clip,receipt):
    """Judge actual motion on the sampled video, without telling the judge a take passed."""
    frames=receipt['frames']
    states=(clip.get('endpoint_route_recovery') or {}).get('original_contract') or contract(clip)
    mechanism = states.get('action_type') == 'single_mechanism'
    guarded = states.get('framing_guard') == FRAMING_GUARD
    framing = _source_framing(clip) if guarded else ''
    classic = not guarded and mechanism and 'endpoint_mode' not in states
    review_inputs = {'expected_start':states['start_state'],'expected_end':states['end_state'],
                     'expected_path':states['visible_process'],'seconds':frames/24}
    key_values = [receipt['sha256'], {field:states.get(field) for field in FIELDS}]
    if guarded:
        review_inputs['expected_framing'] = framing
        key_values.extend(['anchored_staging_full', endpoint_mode(states), framing])
    elif not classic:
        key_values.extend(['anchored_staging_basic', endpoint_mode(states)])
    identity=key(key_values)
    folder=agent.s.run/'media'/'mechanism_reviews'/identity
    cache=folder/'result.json'
    if sha(receipt['path'])!=receipt['sha256']:
        raise Unavailable('Mechanical take differs from its receipt')
    previous=read(cache,attempts=1)
    if previous is not None:
        return previous
    folder.mkdir(parents=True,exist_ok=True)
    # Gemini receives the complete delivered clip for uninterrupted motion; explicit
    # timestamps must identify two different intermediate positions, not just endpoints.
    guidance = (
        'Watch the entire actual video once. ' +
        ('Describe the first view, two DISTINCT visible intermediate physical states AT THE TIMES THEY OCCUR, '
         'and the final settled result. Reject discontinuous or reversed state changes. '
         if mechanism else 'Describe the actual opening layout, any timed changes, and the closing view. '
         'A planned hold should remain legible and stable. ') +
        'If a state is not visible, say so. Do not infer movement from the end images. '
        'Return {"start_matches":bool,"end_matches":bool,'
        '"continuous_progression":bool,"same_subject":bool,"visual_defect":bool,"speech_intrusion":bool,'
        '"states":[{"time_s":number,"observed":"what is visibly happening"}],"summary":"brief observation"}. '
        'Reject reversed motion, an already present endpoint, abrupt materialization, changed objects, '
        'unmotivated duplicates, or cuts in place of the specified physical transition.')
    if classic:
        guidance = (
            'Watch the entire actual video once. Describe the first view, two DISTINCT visible intermediate '
            'physical states AT THE TIMES THEY OCCUR and the final settled result. If a state is not visible, say so. '
            'Do not infer movement from the end images. Return {"start_matches":bool,"end_matches":bool,'
            '"continuous_progression":bool,"same_subject":bool,"visual_defect":bool,"speech_intrusion":bool,'
            '"states":[{"time_s":number,"observed":"what is visibly happening"}],"summary":"brief observation"}. '
            'Reject reversed motion, an already present endpoint, abrupt materialization, changed objects, '
            'unmotivated duplicates, or cuts in place of the specified physical transition.')
    if guarded:
        guidance += (
            ' Check actual camera scale and angle independently at the opening and closing and through the clip. '
            'Even if the same object persists, a wide opening or closing fails a requested macro. '
            'For locked framing, any visible zoom out and back, cut or viewpoint change is a failure. '
            'Allow the action and any camera movement expressly specified. Also return opening_framing_matches, '
            'closing_framing_matches, throughout_framing_matches, and framing_observations with concrete observations '
            'under opening, closing, and throughout.')
    review=agent.artifact('mechanism_review_'+identity,lambda:agent.advisory(
        'camera/process/'+identity,guidance,
        review_inputs,media=[{'path':receipt['path'],'label':'Actual delivered single take'}],
        provider='gemini',max_tokens=1800))
    items=review.get('states')
    if not isinstance(items,list):
        items=[]
    interior=[s for s in items if isinstance(s,dict) and type(s.get('time_s')) in (int,float)
              and 0.1<s['time_s']<frames/24-0.1 and isinstance(s.get('observed'),str) and s['observed'].strip()]
    distinct=any(b['time_s']-a['time_s']>=0.2 and a['observed']!=b['observed'] for a,b in zip(interior,interior[1:]))
    valid_framing = not guarded or bool(framing and all(_framing_observed(review, stage)
                                                      for stage in ('opening','closing','throughout')))
    accepted=(valid_framing and (distinct or not mechanism) and all(review.get(k) is True for k in ('start_matches','end_matches','continuous_progression','same_subject'))
              and all(review.get(k) is False for k in ('visual_defect','speech_intrusion')))
    out={'accepted':accepted,'media_sha256':receipt['sha256'],'review':review}
    write(cache,out)
    return out


def add_process_finding(review, observation):
    updated={**review, 'mechanism_process':observation}
    if observation['accepted']:
        return updated
    evidence=observation['review']
    finding={'id':'camera:actual_mechanism_progression','role':'audiovisual','category':'action_completion',
             'severity':'major','state':'open','kind':'observed_content_defect',
             'observation':evidence.get('summary') or 'The supplied observations do not establish continuous motion through the requested states.',
             'intermediate_states':evidence.get('states',[]),'media_sha256':observation['media_sha256']}
    updated['findings']=[f for f in review.get('findings',[]) if f.get('id')!=finding['id']]+[finding]
    if isinstance(review.get('feedback_decision'),dict):
        updated['feedback_decision']={**review['feedback_decision'],'decision':'revise','mechanism_evidence':finding}
    return updated


def review_shoulder(agent, candidate, review):
    targets = {r['id']: r['shot_camera_requirement'] for r in candidate['references'] if r.get('shot_camera_requirement')}
    if not targets:
        return review
    receipt = candidate['receipt']
    if sha(receipt['path']) != receipt['sha256']:
        raise Unavailable('Camera review media changed')
    identity = key([receipt['sha256'], targets])
    judgement = agent.artifact('shoulder_review_'+identity, lambda: agent.advisory(
        'camera/shoulder/'+identity,
        'Watch the supplied actual take. Assess the over-the-shoulder composition specified for this shot. '
        'Is the back or shoulder of the correct foreground character visibly framing the object or person '
        'they face in depth? A centered portrait of a back or an isolated insert does not establish that relationship. '
        'Identify an actual time and describe both foreground and what is visible beyond it. '
        'Return JSON {matches:bool,time_s:number,foreground:string,background:string,observation:string}.',
        {'directions':targets,'clip_seconds':receipt['frames']/24},
        media=[{'path':receipt['path'],'label':'Actual candidate to review'}], provider='gemini',max_tokens=900))
    t = judgement.get('time_s')
    accepted = (judgement.get('matches') is True and type(t) in (float,int) and 0<=t<receipt['frames']/24
                and all(isinstance(judgement.get(k),str) and judgement[k].strip() for k in ('foreground','background','observation')))
    updated = {**review,'shoulder_composition':{'media_sha256':receipt['sha256'],'accepted':accepted,'observations':judgement}}
    if not accepted:
        finding = {'id':'camera:over_shoulder','role':'visual','category':'composition','severity':'major',
                   'state':'open','kind':'observed_content_defect','media_sha256':receipt['sha256'],
                   'observation':judgement.get('observation') or 'The foreground shoulder and its visible subject could not be established.'}
        updated['findings'] = [f for f in review.get('findings',[]) if f.get('id')!=finding['id']]+[finding]
        if isinstance(review.get('feedback_decision'), dict):
            updated['feedback_decision']={**review['feedback_decision'],'decision':'revise','composition_evidence':finding}
    return updated
