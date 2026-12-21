"""Compile H3 reference labels and speaking roles from host-owned structured data."""
from . import sound_stage
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from . import clip_structure, production_camera, production_story, character_names
from .assets import reference_labels
from .evidence_policy import scripted, dialogue_texts, normal
from .storage import Pending, sha
from . import task_parameters, binding_timeline, voice_lineage, dialogue_integrity
from . import film_style as film_style_policy

VERSION = 'cast_reference_bound'
LEGACY = 'cast_reference_base'
SILENT_POLICY_VERSION = 'h3_nonverbal_scene'
SILENT_POLICY = 'No intelligible speech. Use only nonverbal environment sounds and physical foley.'
CINEMATIC_PROMPT_PROFILE = 'h3_cinematic'
SPEECH_WINDOW_POLICY = 'h3_timed_dialogue_with_nonverbal_holds'
SPEECH_WINDOW_SOUND = 'Use the listed voices only during their timed dialogue windows. Outside those windows, use room tone and physical foley only.'
BASE_FIELDS = ('integrated_multimodal_description', 'overall_soundscape', 'non_diegetic_music')
REFERENCE_FIELDS = ('subject_definitions', 'summary', 'retention_analysis',
                    'detailed_description', 'overall_soundscape', 'non_diegetic_music')
FIELD_LABEL = re.compile(r'(?m)^(' + '|'.join((*BASE_FIELDS, *REFERENCE_FIELDS, 'spoken_content_policy')) + r'):[ \t]*')
SHOT_LABEL = re.compile(r'\[\s*shot\s*\d+\s*\]', re.I)
SPEECH_BLOCK = re.compile(r'<d>.*?</d>', re.S)


def enabled(config):
    return config.get('generation_contract', {}).get('version') in (VERSION, LEGACY)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def text(value):
    value = str(value or '').strip()
    if re.search(r'<\s*(?:Subject|Picture|Audio|Video|d)\b|\bS\d+\b', value, re.I):
        raise ValueError('Structured shot direction cannot introduce independent reference/subject labels')
    return value


def prop_condition(name,state):
    # “state” can introduce reported speech. Leave the silent-shot detector intact.
    return 'Show the '+english_direction(name)+'. Visible detail, '+english_direction(state)+'.'


def english_direction(value):
    value=text(value)
    if re.search(r'[\u3400-\u9fff]',value):
        raise ValueError('H3 guide: non-dialogue direction must be English; keep original speech only inside <d>')
    return value


def direction_sentences(*parts):
    """Separate physical directions without altering the underlying action or words."""
    result = []
    for part in dict.fromkeys(value.strip() for value in parts if value.strip()):
        result.append(part if part[-1] in '.!?' else part + '.')
    return ' '.join(result)


def cinematic_marker(index, frame):
    return '[Shot 1] ' if index == 1 else f'[Shot {index}] At 00:{frame / 24:06.3f}, the camera cuts to '


def cinematic_speech(line, row, language):
    actor = f"{row['subject_label'] or 'the off-screen speaker'} ({row['vocal_id']})"
    lead = f"From approximately {row['start_s']:g}s to {row['end_s']:g}s, {actor}"
    if row['visibility'] == 'off_screen':
        delivery = "says in an off-screen voiceover"
        listeners = ' All visible mouths remain closed for this off-screen line.'
    elif row['visibility'] == 'on_screen':
        delivery = 'speaks visibly with synchronized lips'
        listeners = ''
    else:
        intervals = '; '.join(
            f"{span['start_s']:g}s to {span['end_s']:g}s {span['visibility'].replace('_', '-')}"
            for span in row['visibility_segments'])
        delivery = f"speaks once across these visibility intervals ({intervals})"
        listeners = ' Visible listeners keep their mouths closed.'
    return (f"{lead} {delivery} in the timbre of {row['voice_label']}: "
            f"<d>[{language}] {line['text'].strip()}</d>{listeners}")


def oral_gesture(action, rows):
    return bool(len(rows)==1 and rows[0].get('visibility')=='on_screen' and
                re.search(r"\b(?:(?:sticks?|puts?) (?:his|her|their) tongue out|then bites? (?:his|her|their) (?:lower |upper )?lip)\b", action or '', re.I))

def separate_gesture(action):
    """The lead-in is concurrent with the owned line, only the lip bite follows it."""
    m=re.search(r',\s*then (?=bites? (?:his|her|their) (?:upper |lower )?lip\b)',action,re.I)
    if m and action[:m.start()].strip():
        prefix=action[:m.start()]
        actor=re.match(r'^(<Subject \d+>|[A-Z][a-z]+)\s+',prefix)
        if actor:
            return prefix,actor[1]+' '+action[m.end():].strip()
        return '',action
    return '',action

def nonverbal_tail(rows, end_frame, action=''):
    """Describe a substantial visible hold after the last assigned utterance."""
    if not rows or end_frame / 24 - rows[-1]['end_s'] < .8:
        return ''
    if oral_gesture(action,rows):
        return (f"After the last syllable at about {rows[-1]['end_s']:g}s, finish the silent gesture once, "
                "then rest the lips. Keep only room tone and physical foley through the cut.")
    return (f"After the last syllable at about {rows[-1]['end_s']:g}s, keep visible mouths closed "
            'through the rest of this setup. Continue the visible action with room tone and physical foley.')


def without_spoken_text(value):
    return SPEECH_BLOCK.sub(lambda match: ' ' * len(match[0]), value)


def cinematic_caption_fields(caption, *, referenced, anchored):
    headings = list(FIELD_LABEL.finditer(without_spoken_text(caption)))
    fields = REFERENCE_FIELDS if referenced and not anchored else BASE_FIELDS
    if tuple(match[1] for match in headings) != fields or (not anchored and headings[0].start() != 0):
        raise ValueError('H3 caption fields do not match the requested generation mode')
    ends = [match.start() for match in headings[1:]] + [len(caption)]
    return {match[1]: caption[match.end():end].strip() for match, end in zip(headings, ends)}


def check_cinematic_prompt(caption, clip, config, record, *, referenced, anchored):
    fields = cinematic_caption_fields(caption, referenced=referenced, anchored=anchored)
    direction = fields['detailed_description' if referenced and not anchored else 'integrated_multimodal_description']
    lines = scripted(clip)
    cuts = record.get('camera_segments') or [{'start_frame': 0, 'end_frame': round(clip['seconds'] * 24),
                                             'speech_lines': range(1, len(lines) + 1)}]
    # Parse every actual shot label, including extras, in its order in the body.
    labels = list(SHOT_LABEL.finditer(without_spoken_text(direction)))
    if (len(labels) != len(cuts)
            or any(not direction.startswith(cinematic_marker(index, cut['start_frame']), label.start())
                   for index, (label, cut) in enumerate(zip(labels, cuts), 1))
            or re.match(r'\s*At\s+\d+:\d+', direction[labels[0].end():], re.I)):
        raise ValueError('H3 caption differs from the approved ordered cut markers')
    expected = []
    bindings = record.get('speaking_bindings', [])
    language = task_parameters.language(config)
    bounded_speech = record.get('speech_window_policy') == SPEECH_WINDOW_POLICY
    native=record.get('native_cue')
    if native and (native!=sound_stage.cue(clip,config,{},bindings)
                   or fields['non_diegetic_music'].strip()!=sound_stage.instruction(native)):
        raise ValueError('Unauthorized native instrumental interval')
    if bounded_speech and (sound_stage.TIMED if native else SPEECH_WINDOW_SOUND) not in fields['overall_soundscape']:
        raise ValueError('H3 caption lost its timed sound instruction')
    ends = [match.start() for match in labels[1:]] + [len(direction)]
    sources = (clip.get('camera_segments') or [clip.get('render_spec') or {}]) if record.get('silent_gesture_policy')=='post_line' else [{} for _ in cuts]
    if len(sources)!=len(cuts):
        raise ValueError('H3 setup count differs from the source')
    for label, end, cut, source in zip(labels, ends, cuts, sources):
        body = direction[label.start():end]
        owned = [cinematic_speech(lines[index-1], bindings[index-1], language)
                 for index in cut.get('speech_lines', [])]
        if SPEECH_BLOCK.findall(body) != [SPEECH_BLOCK.search(line)[0] for line in owned] or any(
                line not in body for line in owned):
            raise ValueError('H3 caption moved or changed a literal line or its speaker')
        if bounded_speech:
            tail = nonverbal_tail([bindings[i-1] for i in cut['speech_lines']], cut['end_frame'],source.get('action',''))
            if tail and body.count(tail) != 1:
                raise ValueError('H3 caption lost its nonverbal hold after the assigned line')
        expected.extend(SPEECH_BLOCK.search(line)[0] for line in owned)
    if (SPEECH_BLOCK.findall(caption) != expected
            or re.search(r'<\s*/?\s*d\b', without_spoken_text(caption), re.I)):
        raise ValueError('H3 caption has spoken content outside the approved camera slots')
    if not referenced and re.search(r'<(?:Subject|Picture|Video|Audio)\s+\d+>', direction):
        raise ValueError('Text-only H3 caption names a missing reference')
    return direction


def validate_cast(cast):
    if not isinstance(cast, dict) or not cast:
        raise ValueError('Source plan requires an explicit canonical cast')
    if any(not isinstance(row, dict) or 'voice_asset_id' not in row for row in cast.values()):
        raise ValueError('Canonical roles need explicit image and voice asset ids; use null for a non-speaking role')
    images = [row.get('image_asset_id') for row in cast.values()]
    voices = [row['voice_asset_id'] for row in cast.values() if row['voice_asset_id'] is not None]
    for values in (images, voices):
        if any(not isinstance(v, str) or not v.strip() for v in values) or len(set(values)) != len(values):
            raise ValueError('Canonical roles need distinct explicit image and non-null voice asset ids')


def validate_source(plan, config):
    """Validate source-only contracts before assets; no paths/models are needed."""
    from . import shot_policy
    shot_policy.validate_config(config)
    if not enabled(config):
        return plan
    cast = config.get('generation_contract', {}).get('cast', {})
    validate_cast(cast)
    if not isinstance(plan.get('assets', []), list) or not isinstance(plan.get('clips'), list):
        raise ValueError('Source assets and clips must be explicit lists')
    assets = {}
    for asset in plan.get('assets', []):
        if not isinstance(asset, dict) or not isinstance(asset.get('id'), str):
            raise ValueError('Every planned asset needs a stable explicit id')
        ident = asset['id']
        if ident in assets:
            raise ValueError('Duplicate source asset id; cannot hide competing identity/constraints')
        assets[ident] = asset
    for clip in plan.get('clips', []):
        shot_policy.validate_clip(clip, config)
        direction = clip.get('render_spec')
        if not isinstance(direction, dict) or not all(english_direction(direction.get(k)) for k in ('opening', 'action', 'camera', 'closing')):
            raise ValueError('Source needs complete executable English render_spec before assets')
        raw_lines = clip.get('dialogue', [])
        if not isinstance(raw_lines, list) or any(not isinstance(row, dict) or not isinstance(row.get('speaker'), str) or not isinstance(row.get('text'), str) or not row['text'].strip() for row in raw_lines):
            raise ValueError('Literal dialogue must be a list of explicit speaker/text occurrences')
        asset_ids = clip.get('asset_ids', [])
        if not isinstance(asset_ids, list) or any(not isinstance(ident,str) for ident in asset_ids):
            raise ValueError('Source asset_ids must be a list of stable ids')
        lines = scripted(clip)
        if clip_structure.enabled(config):
            clip_structure.normalize(clip.get('camera_segments'), clip)
        if dialogue_integrity.enabled(config):
            dialogue_integrity.validate_source_language(lines, task_parameters.language(config))
        timeline = clip.get('dialogue_timeline', [])
        if not isinstance(timeline, list) or any(not isinstance(row,dict) for row in timeline):
            raise ValueError('Source timeline must be a list of structured occurrences')
        for index, line in enumerate(lines):
            role = line.get('speaker')
            if role not in cast:
                raise ValueError('Source dialogue names an unknown canonical role')
            if cast[role]['voice_asset_id'] is None:
                raise ValueError('Source dialogue assigns speech to a non-speaking canonical role')
            row = timeline[index] if index < len(timeline) else {}
            if row.get('speaker', role) != role:
                raise ValueError('Source timeline and literal dialogue disagree on speaker')
            left = line.get('on_screen_or_offscreen')
            right = row.get('on_screen_or_offscreen')
            lv = binding_timeline.visibility(left) if left else None
            rv = binding_timeline.visibility(right) if right else None
            if lv and rv and lv != rv:
                raise ValueError('Source dialogue and timeline have contradictory visibility')
    return plan


def visual_cut_cue(value, lines, silent):
    """Optional editorial cues must pass the same visual-only checks as shot directions."""
    if not isinstance(value, str) or not value.strip() or len(value) > 350:
        return ''
    if re.search(r'[<>\[\]{}"“”\u3400-\u9fff]', value) or any(
            normal(row['text']) and normal(row['text']) in normal(value) for row in lines):
        return ''
    # Old director notes sometimes append an interpretation of a spoken line.
    # Retain a self-contained physical cue before that aside, if available.
    speech_context = r'(?:statement|utterance|dialogue|apology|apologies|line|words|syllable|speech)'
    value = re.split(r'\s+(?:as|after|before|while)\b(?=[^.!?]{0,95}\b' + speech_context + r'\b)', value,
                     maxsplit=1, flags=re.I)[0].strip(' ,;')
    if not value or re.search(r'\b' + speech_context + r'\b', value, re.I):
        return ''
    value=dialogue_integrity.photograph_only(value)
    spec = dict.fromkeys(('opening', 'action', 'camera', 'closing'), value.strip())
    clean, audit = dialogue_integrity.visual_only(spec, silent=silent)
    if any(audit[key] for key in ('removed_units', 'trimmed_units', 'fallback_fields')):
        return ''
    return clean['action']



def protect_visible_speaker(opening, camera, table, subjects):
    """In a static two-person setup, a blurred foreground shoulder cannot deliver visible speech."""
    if len(subjects) != 2 or len(table) != 1 or table[0].get('visibility') != 'on_screen':
        return opening, camera
    actor = table[0].get('subject_label')
    if actor not in subjects.values() or not re.search(r'over[- ](?:the[- ])?shoulder|\bOTS\b', camera, re.I):
        return opening, camera
    if not re.search(r'\b(?:static|locked)\b', camera, re.I):
        return opening, camera
    first, sep, rest = opening.partition('. ')
    # Preserve unrelated staging and action clauses. Convert only an explicit
    # occlusion of the speaking actor, never the listener's shoulder.
    if re.search(re.escape(actor)+r"(?:['’]s)?\s+(?:out.of.focus|blurred|soft.focus)\b[^,.;]{0,55}\b(?:shoulder|back)\b",opening,re.I):
        normalized,n=re.subn(re.escape(actor)+r"(?:['’]s)?\s+(?:out.of.focus|blurred|soft.focus)\b[^,.;]{0,55}\b(?:shoulder|back)\b[^,.;]{0,26}\bforeground\b",
            actor+" in clear three-quarter view",opening,flags=re.I)
        if n and not (first.startswith(next(label for label in subjects.values() if label!=actor)+' fills ') and 'foreground, ' in first and sep):
            return normalized, f"Static medium two-shot. Show both actors once. Keep {actor}'s mouth visible for the entire line."
    if not sep or not re.search(re.escape(actor)+r"(?:'s)?\s+blurred\b[^,.;]{0,55}\bshoulder\b[^,.;]{0,24}\bforeground\b", first, re.I):
        return opening, camera
    other = next(label for label in subjects.values() if label != actor)
    if not first.startswith(other+' fills ') or not re.search(r'\bframe, ', first):
        return opening, camera
    suffix = first.split('foreground, ',1)
    if len(suffix)!=2:
        return opening,camera
    return (f"Exactly two people. {actor} faces the camera in three-quarter view opposite {other}, each visible once. "
            + suffix[1]+sep+rest,
            f"Static eye-level medium two-shot. Keep {actor}'s mouth clearly visible throughout the line and both actors' hands in the lower frame.")


def compile(clip, references, config, plan, *, film_style=None):
    from . import character_stages, shot_policy, performance_guard
    character_stages.assert_clip_bindings(clip, config)
    style = film_style_policy.normalize(film_style,config.get('source_text_sha256')) if film_style is not None else film_style_policy.resolve(config)
    cast = config['generation_contract'].get('cast', {})
    if not isinstance(cast, dict) or not cast:
        raise ValueError('An explicit cast table is required')
    from . import paired
    names = character_names.for_clip(clip,cast,plan)
    refs = reference_labels(references)
    if production_camera.route(clip,config)=='fl2va' and not production_camera.matches(clip,refs):
        raise ValueError('Endpoint shot needs its declared ordered first or first/last plates before H3 compilation')
    by_id = {r['id']: r for r in refs}
    if len(by_id) != len(refs):
        raise ValueError('Duplicate reference asset id')
    if character_stages.enabled(config) and config.get('character_reference_policy', {}).get('require_stage_declarations'):
        for reference in refs:
            authority = reference.get('character_stage_authority', {})
            if authority and clip.get('character_stage_bindings', {}).get(authority.get('role'), {}).get('image_asset_id') != reference['id'] and not paired.additional(clip,authority.get('role'),reference):
                raise ValueError('Actual stage reference differs from the source-owned clip binding')
    lines = scripted(clip)
    silent = not lines
    cinematic = production_story.enabled(config)
    text_only = cinematic and not refs
    if cinematic and any(re.search(r'<\s*/?\s*(?:d|scenetrans|cutoff)\b', line['text'], re.I) for line in lines):
        raise ValueError('Literal screenplay dialogue cannot include H3 control tags')
    image_fallbacks = {row['asset_id']: row for row in clip.get('reference_image_fallbacks', [])}
    if silent and any(r['kind'] == 'video' and r.get('include_audio') for r in refs):
        raise ValueError('A nonverbal scene cannot take a reference video with audio')
    subjects, definitions, table, actual_images = {}, [], [], {}
    fallback_subjects = {}
    for role in sorted(cast):
        spec=cast[role]
        stage_bound = role in clip.get('character_stage_bindings', {}) and character_stages.enabled(config)
        stage = clip['character_stage_bindings'][role] if stage_bound else None
        image_id = stage['image_asset_id'] if stage else spec['image_asset_id']
        if image_fallbacks.get(image_id, {}).get('mode') == 'omitted' and image_id not in by_id:
            description = stage['description'] if stage else spec.get('description', '')
            if re.search(r'[\u3400-\u9fff]', description):
                description = ''
            appearance = english_direction(description) or 'the character described in the current shot'
            label = f'<Subject {len(subjects)+1}>'
            if text_only:
                label = dialogue_integrity.clean_silent_direction(appearance) or 'the specified character'
                definitions.append(f'Keep the appearance of the specified character consistent: {label.rstrip(".")}.')
            else:
                definitions.append(f'{label} is {appearance}. Use the current shot to establish the character visually.')
            subjects[role] = label
            fallback_subjects[image_id] = label
            continue
        image = character_stages.resolve_image(clip, role, by_id, config) if stage_bound else by_id.get(image_id)
        if not stage_bound and image is not None and any(a.get('asset_id') in by_id for a in spec.get('approved_image_aliases', [])):
            raise ValueError('Ambiguous canonical and variant images for one cast role')
        if image is None and not stage_bound:
            aliases=[]
            for approved in spec.get('approved_image_aliases', []):
                actual=by_id.get(approved.get('asset_id'))
                if actual is None:
                    continue
                if (approved.get('parent_image_asset_id') != spec['image_asset_id']
                        or actual.get('kind') != 'image' or actual.get('sha256') != approved.get('sha256')):
                    raise ValueError('Character image variant differs from its explicit SHA-bound canonical approval')
                aliases.append(actual)
            if len(aliases)>1:
                raise ValueError('Ambiguous character image variants; one actual image per cast role is required')
            image=aliases[0] if aliases else None
        if image:
            if image['kind'] != 'image':
                raise ValueError('Cast image binding is not an image')
            subjects[role] = f'<Subject {len(subjects)+1}>'
            actual_images[role]=image
            if silent:
                definitions.append(f"{subjects[role]} is identified by {image['h3_label']}; preserve the exact pictured face, age and visible identifying features.")
            elif dialogue_integrity.enabled(config) or stage_bound:
                # Cast descriptions contain plot analysis in imported benchmark roles.
                # The bound image is the identity authority; never recite role biography.
                stage = clip.get('character_stage_bindings', {}).get(role) if stage_bound else None
                appearance = ('Preserve the same person facial identity and the age shown in this exact stage reference: '
                              + english_direction(stage['description']) + '. ' +
                              ' '.join(english_direction(v) for v in stage.get('appearance', {}).values())) if stage else 'Preserve the pictured facial identity, age and appearance.'
                if image.get('production_asset_state'):
                    appearance = 'Preserve the face, age and visible features in the bound image. Follow the current shot for held objects and actions.'
                definitions.append(f"{subjects[role]} is the character identified by {image['h3_label']}; {appearance}")
            else:
                definitions.append(f"{subjects[role]} is {english_direction(spec.get('description', 'the specified adult character'))}, identified by {image['h3_label']}.")
            if image.get('reference_view') == 'turnaround':
                definitions.append(f"{image['h3_label']} shows one person in several recorded views. "
                    'Use the views for identity in each shot. Render one instance of this person. '
                    'Do not reproduce the grid, split-screen or simultaneous copies.')
            if image.get('image_state_fallback'):
                fallback_subjects[image['id']] = subjects[role]
                definitions.append(f"{image['h3_label']} guides facial identity and age only. "
                                   'Use the shot directions for setting, camera, clothing, hands and props.')
    if names:
        for role in actual_images:
            definitions.append(character_names.declaration(subjects[role],names[role]))
    extra=paired.instances(clip,refs,actual_images,len(subjects))
    for v in extra.values():
        base=subjects[v['role']]
        definitions.append(f"{v['subject_label']} is the second visible form of {base}, identified by {v['image_label']}. Keep the same facial identity, but distinct clothing and positions. Show both forms for their shared action. " + ('Only the assigned form moves its lips for each line.' if lines else ''))
    for ref in refs:
        if ref['id'] in extra:continue
        if ref['kind'] == 'image' and ref['id'] not in {v['id'] for v in actual_images.values()}:
            guide = ('Match its architecture, geometry and prop placement. Render them in the declared whole-film visual style; '
                     'use the current shot for lighting rather than inheriting photographic material finish from this reference'
                     if style else 'Match its architecture, lighting, materials and prop placement')
            if clip.get('director_beats'):
                guide = ('Match enduring geometry, orientation and pictured design. For current position, '
                         'ownership and movement follow the approved shot action')
            definitions.append(f"{ref['h3_label']} is the setting/prop reference. {guide}; do not display the reference image itself.")
        elif cinematic and ref['kind'] == 'video':
            definitions.append(f"{ref['h3_label']} supplies the visual motion and spatial continuity relevant to this shot.")
    if any(line['speaker'] in cast and cast[line['speaker']].get('voice_asset_id') is None for line in lines):
        raise ValueError('Cannot compile speech for a non-speaking canonical role')
    if cinematic or dialogue_integrity.enabled(config):
        dialogue_integrity.validate_source_language(lines, task_parameters.language(config))
    vocal_roles = dict.fromkeys(line['speaker'] for line in lines) if cinematic else sorted(cast)
    vocal_ids = {role: f'S{i}' for i, role in enumerate(vocal_roles, 1)}
    timelines = binding_timeline.groups(lines, plan.get('dialogue_timeline', []),
        clip.get('dialogue_timeline', []), allow_partition=config['generation_contract']['version']==VERSION)
    speech = []
    defined_voices = set()
    for index, (line, parts) in enumerate(zip(lines, timelines)):
        timing=parts[0]
        role = line['speaker']; spec = cast.get(role)
        if not spec or timing.get('speaker') != role:
            raise ValueError('Script and timeline disagree on speaker')
        if cinematic and len(parts) == 1 and timing.get('text', line['text']) != line['text']:
            raise ValueError('Local timing cannot change literal screenplay dialogue')
        segments=[]
        for part in parts:
            visible=binding_timeline.visibility(part.get('on_screen_or_offscreen'))
            begin,finish=part.get('start_s'),part.get('end_s')
            if any(isinstance(x,bool) or not isinstance(x,(int,float)) for x in (begin,finish)) or not 0<=begin<finish<=clip['seconds']-.5:
                raise ValueError('Speech timeline must reserve a real closing handle')
            if segments and begin<segments[-1]['end_s']:
                raise ValueError('Partition times must be ordered and non-overlapping')
            segments.append({'start_s':begin,'end_s':finish,'visibility':'on_screen' if visible=='on_screen' else 'off_screen'})
        on_screen = any(x['visibility']=='on_screen' for x in segments)
        authority=clip.get('dialogue_timeline',[])
        if index<len(authority) and authority[index].get('on_screen_or_offscreen'):
            required=binding_timeline.visibility(authority[index]['on_screen_or_offscreen'])
            if any(x['visibility']!=required for x in segments):
                raise ValueError('Local timing cannot silently change the source event speaking visibility')
        if cinematic and line.get('on_screen_or_offscreen'):
            required = binding_timeline.visibility(line['on_screen_or_offscreen'])
            if any(span['visibility'] != required for span in segments):
                raise ValueError('Local timing cannot change explicit screenplay speaking visibility')
        if on_screen and role not in subjects:
            raise ValueError('Visible speaker has no bound character image')
        voice = voice_lineage.resolve(by_id,spec['voice_asset_id'],role)
        if not voice or voice['kind'] != 'audio' or voice.get('speaker') != role or voice.get('track_type') not in ('synthetic_voice', 'isolated_voice'):
            raise ValueError('Speaker needs its own isolated, explicitly labelled voice reference')
        start, end = segments[0]['start_s'], segments[-1]['end_s']
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in (start, end)) or not 0 <= start < end <= clip['seconds'] - .5:
            raise ValueError('Speech timeline must reserve a real closing handle')
        if cinematic and table and start < table[-1]['end_s']:
            raise ValueError('H3 speech windows must not overlap or reverse screenplay order')
        fallback = 'the off-screen speaker' if cinematic or task_parameters.enabled(config) else 'the off-screen adult speaker'
        actor = subjects.get(role, fallback)+' ('+vocal_ids[role]+')'
        if not cinematic or role not in defined_voices:
            forms=[v['subject_label'] for v in extra.values() if v['role']==role]
            if forms:
                definitions.append(f"{voice['h3_label']} guides the same voice for {actor} and {', '.join(forms)}. Use each timed line exactly once.")
            else:
                definitions.append(f"{voice['h3_label']} is ONLY the voice timbre of {actor}; it never belongs to another visible person.")
            defined_voices.add(role)
        image_id = actual_images.get(role, {}).get('id', spec['image_asset_id'])
        if (role not in actual_images and role in subjects) or (character_stages.enabled(config)
                and role in clip.get('offscreen_voice_only_roles', [])):
            image_id = None
        table.append({'script_index': index, 'speaker': role, 'vocal_id':vocal_ids[role], 'subject_label': subjects.get(role),
                      'image_asset_id': image_id, 'image_label': actual_images.get(role,{}).get('h3_label'),
                      'voice_asset_id': voice['id'], 'voice_label': voice['h3_label'], 'voice_sha256': voice['sha256'],
                      'visibility': ('on_screen' if on_screen else 'off_screen') if len(parts)==1 else 'segmented', 'start_s': start, 'end_s': end})
        instance=paired.choose(line,extra,clip) if on_screen else None
        if instance:
            table[-1].update({k:instance[k] for k in ('subject_label','image_label','image_asset_id')})
            actor=instance['subject_label']+' ('+vocal_ids[role]+')'
        if voice['id']!=spec['voice_asset_id']:
            table[-1]['canonical_voice_asset_id']=spec['voice_asset_id']
            table[-1]['voice_lineage_authority']=deepcopy(voice['canonical_voice_authority'])
        if len(parts)>1:
            table[-1]['visibility_segments']=segments
        if cinematic:
            speech.append(cinematic_speech(line, table[-1], task_parameters.language(config)))
        else:
            if len(parts)==1:
                delivery='visibly with synchronized lips' if on_screen else 'off-screen; visible listeners remain silent'
            else:
                delivery='through one continuous scripted occurrence, with these explicit visibility intervals: '+ '; '.join(
                    f"{x['start_s']:g}s to {x['end_s']:g}s " + ('on-screen with synchronized lips' if x['visibility']=='on_screen' else 'off-screen; visible listeners remain silent') for x in segments)
            speech.append(f"From approximately {start:g}s to {end:g}s, {actor} speaks {delivery} in the timbre of {voice['h3_label']}, naturally and completely: <d>[{task_parameters.language(config)}] {line['text'].strip()}</d>")
    allowed_voices = {row['voice_asset_id'] for row in table}
    from . import completion_memory
    sounds=[]
    for r in refs:
        if r['kind']!='audio' or r['id'] in allowed_voices:
            continue
        a=r.get('sound_reference_authority',{})
        if (not completion_memory.enabled(config) or r['id'] not in clip.get('sound_asset_ids',[])
                or a.get('asset_id')!=r['id'] or a.get('role') not in ('music','ambience')
                or a.get('speech_present') is not False or a.get('human_vocalization') is not False
                or not a.get('asset_action_receipt_id') or a.get('selected_sha256')!=r['sha256']
                or sha(a['path'])!=a['sha256'] or r.get('review_status')!='PASS'
                or (a['role']=='music' and (shot_policy.no_score(config) or clip.get('music_asset_id')!=r['id']))):
            raise ValueError('Unassigned voice/music reference cannot enter this generation')
        sounds.append({'asset_id':r['id'],'label':r['h3_label'],'authority':deepcopy(a)})
        if silent:
            definitions.append(f"{r['h3_label']} guides only the {a['role']} sound texture.")
        else:
            definitions.append(f"{r['h3_label']} guides only the {a['role']} sound texture; contains no speech or human vocalization. Do not copy its signal or words.")
    music=any(r['authority']['role']=='music' for r in sounds)
    if clip.get('director_beats') and not production_camera.is_anchored(refs):
        missing = set(clip.get('continuity_refs', ())) - {r['id'] for r in refs if r['kind']=='image'}
        # A reviewed omission retains the scene requirements as text. Unknown or locked
        # missing references still block dispatch; never manufacture a picture label.
        locked = config.get('industrial_production') or {}
        protected = set(locked.get('locked_asset_states', ())) | set(locked.get('locked_asset_views', ()))
        for asset_id in missing.copy() - protected:
            fallback = image_fallbacks.get(asset_id, {})
            if (config.get('production_assets_enabled') and fallback.get('mode') == 'omitted'
                    and fallback.get('selected_sha256', False) is None
                    and re.fullmatch(r'[0-9a-f]{64}', str(fallback.get('original_binding_sha256', '')))
                    and fallback.get('requirements') and asset_id not in by_id):
                missing.remove(asset_id)
        if missing:
            raise ValueError('Missing required scene or prop reference: '+', '.join(sorted(missing)))
    from . import coverage_fix
    coverage = bool(config.get('director_handoff') and clip.get('director_beats') and not production_camera.is_anchored(refs))
    direction = shot_policy.execution_direction(clip, plan)
    if coverage and isinstance(direction,dict):
        direction={k:coverage_fix.physical(v) if isinstance(v,str) and k!='camera' else v for k,v in direction.items()}
        if lines and len(clip.get('visible_roles',[]))==1:
            direction['action']=coverage_fix.visible_performance(direction['action'])
        direction['opening']=coverage_fix.safe_opening(direction.get('opening',''),clip)
        if not clip.get('camera_segments'):
            direction['camera']=coverage_fix.lens(direction.get('camera',''),clip,plan)
            if len(clip.get('visible_roles',[]))==1 and lines and re.search(r'over[- ].*shoulder|from behind',direction['camera'],re.I):
                direction['camera']='Front three-quarter medium close-up of the only visible actor.'
    if clip.get('endpoint_route_recovery') and production_camera.contract(clip).get('action_type') == 'reference_action':
        target = clip['endpoint_route_recovery']['original_contract']
        direction = {'opening': target['start_state'], 'action': target['visible_process'],
                     'camera':clip['render_spec']['camera'], 'closing':target['end_state']}
    if not isinstance(direction, dict):
        raise ValueError('Local planner must provide structured render_spec, not free reference-numbered caption')
    if cinematic or dialogue_integrity.enabled(config) or silent:
        direction, direction_audit = dialogue_integrity.visual_only(direction, silent=silent)
    else:
        direction_audit = None
    fields = [english_direction(direction.get(k)) for k in ('opening', 'action', 'camera', 'closing')]
    fields = [character_names.label_direction(value,names,cast,subjects) for value in fields]
    if not all(fields):
        raise ValueError('render_spec needs opening, action, camera and closing')
    for field in fields:
        if '<d>' in field or any(normal(row['text']) in normal(field) for row in lines):
            raise ValueError('Only the host speech block may quote the scripted line')
    cuts = []
    if clip_structure.enabled(config) and clip.get('camera_segments'):
        cuts = clip_structure.normalize(clip['camera_segments'], clip)
        if coverage and plan.get('coverage_retry'):
            trial = [{**cut,'camera':coverage_fix.lens(cut['camera'],clip,plan,i)} for i,cut in enumerate(cuts)]
            try:
                cuts=clip_structure.normalize(trial,clip)
            except ValueError:
                pass  # Invalid optional framing never changes approved coverage.
        if not clip.get('director_beats'):
            cuts = clip_structure.local_amendment({**clip, 'camera_segments': cuts}, plan.get('camera_amendments'))
        if cinematic and speech and not all('speech_lines' in cut for cut in cuts):
            raise ValueError('Each H3 camera setup needs explicit speech ownership; use an empty list for silent setups')
        clip_structure.check_speech_windows(clip,cuts,table)
    if coverage and coverage_fix.near_stop(clip):
        if cuts:
            cuts=coverage_fix.block_encounter(clip,cuts)
        else:
            fields[0]=coverage_fix.clear_lane(fields[0])
    if not cuts and lines:
        if cinematic:
            fields[0], fields[2] = protect_visible_speaker(fields[0], fields[2], table, subjects)
        fields[2] = clip_structure.speaker_framing(fields[2], {
            row['speaker'] for row in table if row['visibility'] != 'off_screen'})
    speech_retake = plan.get('speech_retake_framing')

    has_gesture = bool(coverage and cinematic and speech and any(oral_gesture(cut.get('action',''),[table[i-1] for i in cut.get('speech_lines',[])]) for cut in cuts))
    retry_silence = bool(coverage and speech and (plan.get('coverage_retry') or {}).get('stop_extra_speech'))
    def retake_camera(current, rows):
        visible_speakers = list(dict.fromkeys(row['subject_label'] for row in rows
                                             if row['visibility'] != 'off_screen' and row['subject_label']))
        if not (type(speech_retake) is int and speech_retake > 1 and visible_speakers):
            return current
        if len(visible_speakers) > 1:
            framing = 'Locked eye-level medium two-shot' if speech_retake % 2 == 0 else 'Locked diagonal medium two-shot'
        else:
            framing = 'Locked eye-level medium close-up' if speech_retake % 2 == 0 else 'Static three-quarter medium close-up'
        return (f"{framing} on {' and '.join(visible_speakers)}. Keep the speaking mouth readable "
                "from first to last syllable, and show the specified physical action in the same frame. "
                "Only the active speaker articulates; preserve the other characters' positions and silent reactions.")

    if not cuts:
        if coverage and cinematic:
            fields=list(map(performance_guard.gesture,fields))
            if not re.search(r'\b(?:enters?|steps? into|walks? in)\b',fields[1],re.I):
                fields[0]=performance_guard.occupied(fields[0],clip.get('visible_roles'))
        fields[2] = retake_camera(fields[2], table)
    opening = direction_sentences(fields[0], fields[2]) if cinematic else ''
    shot_blocks = '[Shot 1] ' + (direction_sentences(opening, fields[1], fields[3]) if cinematic else ' '.join(fields))
    remaining_speech = speech
    if cinematic and not cuts and speech:
        single_action=(clip.get('render_spec') or {}).get('action','')
        has_gesture = bool(coverage and oral_gesture(single_action,table) and oral_gesture(fields[1],table))
        tail = nonverbal_tail(table, round(clip['seconds'] * 24), single_action if has_gesture else '')
        performance = ('[Shot 1] ' + direction_sentences(opening, fields[1]), *speech)
        timing = clip.get('production_timing')
        overlap = timing.get('speech_over_action') if isinstance(timing, dict) else None
        if len(speech) == 1 and len(timelines[0]) == 1 and type(overlap) is bool:
            relation = (
                'Start the line at its marked time while the physical action unfolds. '
                'Perform the action and the line as one overlapping beat.' if overlap else
                'Keep the timed line and the main physical action in separate beats. '
                'Preserve the marked dialogue window and the described physical action order.'
            )
            performance = ('[Shot 1] ' + opening, speech[0], relation, direction_sentences(fields[1]))
        if has_gesture:
            lead,after=separate_gesture(fields[1])
            performance=('[Shot 1] '+direction_sentences(opening,lead), speech[0], 'Only after the final syllable, in silence:',direction_sentences(after))
        shot_blocks = '\n'.join(part for part in (*performance, tail, direction_sentences(fields[3])) if part)
        remaining_speech = []
    if cuts:
        blocks = []
        inline_speech = bool(speech) and all('speech_lines' in cut for cut in cuts)
        marker = cinematic_marker if cinematic else clip_structure.marker
        for index, (cut, (start, end)) in enumerate(zip(cuts, clip_structure.frame_ranges(cuts, clip['seconds'])), 1):
            direction_parts = {key: cut[key] for key in clip_structure.FIELDS}
            if coverage:
                for k in ('opening','action','closing'):
                    direction_parts[k]=coverage_fix.physical(direction_parts[k]) or direction_parts[k]
                direction_parts['opening']=coverage_fix.safe_opening(direction_parts['opening'],clip)
                if config.get('director_handoff'):
                    for key in ('opening','action','closing'):
                        direction_parts[key]=performance_guard.gesture(direction_parts[key])
                    if not re.search(r'\b(?:enters?|steps? into|walks? in)\b',direction_parts['action'],re.I):
                        direction_parts['opening']=performance_guard.occupied(direction_parts['opening'],cut['visible_roles'])
            direction_parts, audit = dialogue_integrity.visual_only(direction_parts, silent=silent)
            if audit.get('fallback_fields') or any(normal(line['text']) in normal(value)
                    for line in lines for value in direction_parts.values()):
                raise ValueError('Camera segment must retain visual direction and may not contain scripted words')
            direction_parts = {key:character_names.label_direction(value,names,cast,subjects) for key,value in direction_parts.items()}
            if any(role not in subjects for role in cut['visible_roles']):
                raise ValueError('Camera segment needs an actual bound portrait for each visible character')
            visible = ' '.join([subjects[role] for role in cut['visible_roles']]+[v['subject_label'] for v in extra.values() if v['role'] in cut['visible_roles']])
            cast_direction = ('Visible cast: ' + visible + '. ') if visible else 'No cast visible. '
            if (config.get('director_handoff') and not visible
                    and (any('<Subject ' in v for v in direction_parts.values()) or
                         (clip.get('visible_roles') and re.search(
                             r"\b(?:their|his|her|both characters'|both pairs of)\s+(?:feet|shoes|hands|fingers|boots)\b",
                             direction_parts.get('action',''), re.I)))):
                cast_direction = 'Isolate the action detail without showing any faces. '
            if inline_speech:
                direction_parts['camera'] = retake_camera(direction_parts['camera'],
                                                           [table[i-1] for i in cut['speech_lines']])
                cut['camera'] = direction_parts['camera']
            delayed = (coverage and cinematic and inline_speech and oral_gesture(direction_parts['action'],
                       [table[i-1] for i in cut['speech_lines']]))
            lead,after=separate_gesture(direction_parts['action']) if delayed else (direction_parts['action'],'')
            # On a confirmed extra-voice retake, give the timed performance
            # priority over gesture prose, without moving a cut, word or role.
            concurrent = (coverage and cinematic and inline_speech
                          and performance_guard.simultaneous(clip,cut,table,delayed))
            parallel_action = ''
            if concurrent:
                if retry_silence:
                    parallel_action,lead = lead,''
                else:
                    lead = ('At the onset of the timed line, begin this movement concurrently, keeping the face visible: '
                            + lead)
            if cinematic:
                setup = direction_sentences(direction_parts['camera'], direction_parts['opening'],
                                            cast_direction, lead)
            else:
                setup = cast_direction + ' '.join(direction_parts.values())
            if coverage:
                setup += coverage_fix.insert_blocking(clip,index-1,(plan.get('coverage_retry') or {}).get('take'))
            block = marker(index, start) + setup
            if cinematic and index > 1:
                # Only a two-setup clip has an unambiguous clip-level cut note.
                legacy = clip if len(cuts) == 2 else {}
                trigger = visual_cut_cue(cut.get('cut_on') or legacy.get('cut_on'), lines, silent)
                reveal = visual_cut_cue(cut.get('reveal') or legacy.get('reveal'), lines, silent)
                if coverage and config.get('director_handoff'):
                    trigger,reveal=map(performance_guard.gesture,(trigger,reveal))
                if trigger:
                    trigger = character_names.label_direction(trigger, names, cast, subjects)
                    blocks[-1] += '\n' + direction_sentences('Cut on: ' + trigger)
                if reveal:
                    reveal = character_names.label_direction(reveal, names, cast, subjects)
                    block = block.replace(setup, setup + ' ' + direction_sentences('At the cut, reveal: ' + reveal), 1)
            if inline_speech:
                owned = cut['speech_lines']
                block += '\n' + ('\n'.join(speech[line-1] for line in owned) if owned
                                  else 'This setup is silent. All visible mouths remain closed.')
                if parallel_action:
                    block += '\n' + direction_sentences('During that same line, in the same frame: '+parallel_action)
                if cinematic:
                    tail = nonverbal_tail([table[i-1] for i in owned], end,cut['action'] if has_gesture else '')
                    if delayed:
                        block += '\nOnly after the final syllable, in silence: ' + direction_sentences(after)
                    if tail:
                        block += '\n' + tail
            if cinematic:
                if not coverage or not direction_parts['action'].rstrip(' .').endswith(direction_parts['closing'].strip(' .')):
                    block += '\n' + direction_sentences(direction_parts['closing'])
            blocks.append(block)
        if inline_speech:
            remaining_speech = []
        shot_blocks = ('Use the timed hard cuts below in order, with continuous scene time. '
                       'No fades, dissolves, picture grid or repeated actions.\n' + '\n'.join(blocks))
    retention='\n'.join((f"{label}: keep the described appearance consistent through the clip."
        if role not in actual_images else
        f"{label}: preserve the same person and the exact declared age stage; apply the declared clip wardrobe/appearance instead of freezing portrait clothing."
        if character_stages.enabled(config) and role in clip.get('character_stage_bindings', {}) else
        f"{label}: fully_preserved - preserve the bound character identity, clothing and appearance.") for role,label in subjects.items())
    retention+='\nVisual setting references guide the location and props.'
    if cinematic:
        retention += ''.join(f"\n{label}: reference - use its timbre only and leave out the sample words and signal."
                             for label in dict.fromkeys(row['voice_label'] for row in table))
        retention += ''.join(f"\n{row['label']}: reference - use only its {row['authority']['role']} texture."
                             for row in sounds)
    elif not silent:
        retention+=' Audio references guide timbre only; do not copy their words or original signal.'
    summary_kind = f'clip edited into {len(cuts)} shots' if cuts else 'shot'
    context = 'narrative film' if style else task_parameters.shot_context(config)
    endpoint = production_camera.enabled(config) and production_camera.is_anchored(refs)
    native = (sound_stage.cue(clip,config,plan,table)
              if cinematic and coverage and not music and not sounds and not endpoint and not has_gesture else None)
    if endpoint:
        if production_camera.route(clip,config) != 'fl2va':
            raise ValueError('Endpoint plates conflict with the present shot')
        caption = production_camera.caption(clip,refs,plan)
    elif cinematic:
        shot_context = context
        if silent:
            shot_context = dialogue_integrity.clean_silent_direction(shot_context) or 'cinematic'
        soundscape = 'Quiet, physically justified scene ambience and foley.'
        if clip.get('director_beats'):
            from .director_handoff import foley as h_scene_foley
            cue = h_scene_foley(clip)
            if cue:
                soundscape += ' Synchronize these physical sounds once with their pictured or offscreen causes: ' + character_names.label_direction(cue,names,cast,subjects)
        if speech:
            soundscape += ' ' + SPEECH_WINDOW_SOUND
        ambience = [row['label'] for row in sounds if row['authority']['role'] == 'ambience']
        if ambience:
            soundscape += f" Match the ambience texture of {', '.join(ambience)}."
        score = 'N/A'
        if music:
            cue = next(row['label'] for row in sounds if row['authority']['role'] == 'music')
            score = f'One quiet instrumental cue follows {cue} and fades out before the shot ends.'
        targets=clip
        if coverage:
            targets=deepcopy(clip)
            for field in ('entry_state','exit_state'):
                if targets.get(field):
                    targets[field]=sound_stage.stage_state(coverage_fix.safe_opening(targets[field],clip))
                    if not targets[field] or 'in a continuous shot' in targets[field]:
                        targets[field]=None
            for beat in targets.get('action_beats',[]):
                for key in ('action','visible_result'):
                    beat[key]=coverage_fix.physical(beat[key]) or beat[key]
                    if lines and len(clip.get('visible_roles',[]))==1:
                        beat[key]=coverage_fix.visible_performance(beat[key])
        physical_targets = character_names.label_direction(shot_policy.source_conditions(targets, config, silent=silent),names,cast,subjects)
        if coverage:
            physical_targets=performance_guard.gesture(physical_targets)
            first=cuts[0] if cuts else {'action':fields[1],'visible_roles':clip.get('visible_roles')}
            if not re.search(r'\b(?:enters?|walks? in|steps? into)\b',first['action'],re.I):
                entry,sep,rest=physical_targets.partition('entry_state target:')
                if sep:
                    before,tail,after=rest.partition('exit_state target:')
                    physical_targets=entry+sep+performance_guard.occupied(before,first['visible_roles'])+tail+after
            if cuts and not silent:
                physical_targets=performance_guard.consolidate(physical_targets,shot_blocks)
        if coverage:
            if clip.get('action_boundary'):
                from .action_sync import clock
                physical_targets+=clock(clip,table,names,cast,subjects)
            from .shot_intent import split_motion
            evidence=[]
            for state in (clip.get('asset_requirements') or {}).values():
                if isinstance(state,dict):evidence+=split_motion(clip,state)[1]
            if evidence:physical_targets+=' '+' '.join(dict.fromkeys(evidence))
            contact=coverage_fix.contact_direction(clip,(plan.get('coverage_retry') or {}).get('take'))
            if contact:physical_targets+=' '+contact
            if lines and len(clip.get('visible_roles') or []) == 2:
                physical_targets += (' Preserve screen direction and matched eyelines between views. '
                                     'Show any change of sides as it happens.')
        if coverage and coverage_fix.near_stop(clip):
            physical_targets += ' ' + coverage_fix.motion_constraint(clip,(plan.get('coverage_retry') or {}).get('take'))
        body = '\n'.join(part for part in (shot_blocks, physical_targets) if part)
        if cuts and config.get('shooting_director') and physical_targets:
            body = ('Continuity across the entire clip (perform each event once): ' + physical_targets
                    + '\nPhotograph that action in the following order:\n' + shot_blocks)
        if config.get('director_handoff'):
            from .continuity import stage_body, insert_contacts
            visible = clip.get('visible_roles') or []
            contacts = insert_contacts(clip, names)
            body = stage_body(body, names, visible, contacts=contacts)
            if has_gesture:
                body = body.replace('from first to last syllable, and show the specified physical action in the same frame.', 'from first to last syllable, then show the silent gesture in the same setup.')
            if contacts:
                soundscape = stage_body(soundscape, names, visible, contacts=contacts)
                body = ('Show just the object and two distinct hands in succession, all faces out of frame. '
                        'The first hand withdraws before the second enters from the opposite edge. '
                        'Perform the pair of contacts once in the written order. Keep the surrounding set in soft focus.\n' + body)
            if visible:
                body = ('Keep only the listed foreground actors in view. Preserve each face across angles. '
                        + ('Frame the single actor alone, with the other side outside frame. ' if len(visible)==1 and not extra else '')
                        + '\n' + body)
        if config.get('director_handoff'):
            if speech and len(table)==1 and table[0].get('visibility')=='on_screen' and not has_gesture:
                body = ('One delivery only. After the line, lips relax closed. Continue the scheduled action and listener response without extra waiting.\n' + body)
            body = ('Edge-to-edge live image throughout. Fill all four edges with the scene.\n' + body)
            if not music and not native:
                soundscape += ' Diegetic sound only. No music or score.'
                if coverage and (config.get('editing_policy') or {}).get('background_music')=='none':
                    soundscape += ' Keep continuous unpitched location ambience through holds, reactions and the final frame.'
                    retry = plan.get('coverage_retry') or {}
                    if speech or retry.get('repair_ambience') is True:
                        soundscape += coverage_fix.sound_direction(plan,config)
                if speech and len(table)>1 and cuts and not cuts[-1].get('speech_lines') and all('speech_lines' in t for t in cuts):
                    soundscape += ' After the last timed line, mouths remain at rest. Carry the rest of the scene with low environmental sound and movement noise alone, at a steady level through the cut.'
        if coverage and silent and not music and not sounds and not clip.get('nonverbal_events'):
            still, bed = coverage_fix.silent_performance(clip,plan,body)
            if still:
                body = still + '\n' + body
            soundscape += bed
        if retry_silence:
            # Do not replay words from the failed take or repeat any quoted block.
            body += ('\nThe final written syllable ends all vocal sound. For the remaining time '
                     'play the reaction silently through eyes and hands. No reply or further articulation.')
            soundscape += (' End the vocal track at the final word. Continue only the location bed '
                           'and the physical sounds of the pictured action to the edit.')
        if coverage and speech:
            soundscape += sound_stage.sound_note(clip,table,plan)
        if native:
            score=sound_stage.instruction(native)
        if text_only:
            if definitions:
                body = body.replace('[Shot 1] ', '[Shot 1] ' + ' '.join(definitions) + ' ', 1)
            body = body.replace('[Shot 1] ', f'[Shot 1] {shot_context.capitalize()} style. ', 1)
            caption = (f'integrated_multimodal_description: {body}\n\n'
                       f'overall_soundscape: {soundscape} {SILENT_POLICY}\n\nnon_diegetic_music: {score}\n')
        else:
            policy = SILENT_POLICY if silent else (
                f'Speak only the literal dialogue blocks once in {task_parameters.language(config)}. '
                'No additional lines, translations or improvised words. '
                'Preserve the full final syllable and the settled closing handle. '
                'The bound voice references guide timbre only. Keep all other human voices quiet.')
            caption = ('subject_definitions:\n' + '\n'.join(definitions) + '\n\n'
                       f'summary:\n[reference generation] One complete {shot_context} {summary_kind}. {policy}\n\n'
                       f'retention_analysis:\n{retention}\n\ndetailed_description:\n{body}\n\n'
                       f'overall_soundscape:\n{soundscape}\n\nnon_diegetic_music:\n{score}\n')
    else:
        caption = ('subject_definitions:\n' + '\n'.join(definitions) +
                   f"\n\nsummary:\nOne complete {context} {summary_kind}, approximately {clip['seconds']:g} seconds. No background music.\n\ndetailed_description:\n" +
                   shot_blocks + '\n' + character_names.label_direction(shot_policy.source_conditions(clip, config),names,cast,subjects) + '\n' + '\n'.join(remaining_speech) +
                   '\nOnly the listed speakers speak, once per listed occurrence. Preserve the full final syllable and a settled silent closing handle. Do not rush, stutter, repeat, add words, narration or music.\n'
                   'overall_soundscape:\nNative dialogue, quiet scene ambience and physically justified foley. No non-diegetic music.\n\nnon_diegetic_music:\nNone.\n')
        if silent:
            shot_context = dialogue_integrity.clean_silent_direction(context) or 'cinematic'
            caption = (
                'subject_definitions:\n' + '\n'.join(definitions)
                + f"\n\nsummary:\nOne complete {shot_context} {summary_kind}, approximately {clip['seconds']:g} seconds."
                + '\n\nspoken_content_policy:\n' + SILENT_POLICY
                + '\n\nretention_analysis:\n' + retention
                + '\n\ndetailed_description:\n' + shot_blocks
                + '\n' + character_names.label_direction(shot_policy.source_conditions(clip, config, silent=True),names,cast,subjects)
                + '\n\noverall_soundscape:\nQuiet, physically justified scene ambience and foley.'
                + (' One quiet, purely instrumental cue guided by the bound reference.' if music else '')
                + '\n\nnon_diegetic_music:\n' + ('One short instrumental cue.' if music else 'None.') + '\n'
            )
        elif dialogue_integrity.enabled(config):
            lang = task_parameters.language(config)
            spoken = ('Only the literal text inside the delimited dialogue blocks is spoken, exactly once, in '+lang+'. '
                      'Visual directions and reference descriptions are silent instructions. '
                      'Story location, nationality and accent never change the spoken language. No translation or narrator.')
            caption = caption.replace('detailed_description:\n', 'spoken_content_policy:\n'+spoken+'\n\ndetailed_description:\n')
        if music and not silent:
            caption=caption.replace('No background music.','One quiet sparse instrumental cue, below the native dialogue and foley.')
            caption=caption.replace('add words, narration or music.','add words or narration. Keep the instrumental cue quiet.')
            caption=caption.replace('No non-diegetic music.','The isolated instrumental cue gently fades out before this shot ends; do not imply an adjacent continuing score.')
            caption=caption.replace('non_diegetic_music:\nNone.','non_diegetic_music:\nOne short quiet instrumental cue guided by the explicitly bound music reference.')
        if not silent:
            caption=caption.replace('\n\ndetailed_description:' , '\n\nretention_analysis:\n'+retention+'\n\ndetailed_description:',1)
    worn = []
    if config.get('director_handoff') and not endpoint and subjects and not text_only:
        from . import narrative
        worn = narrative.worn_items(clip,subjects,actual_images,cast,silent)
        if worn:
            instruction = ('Wearer continuity when visible: ' + '; '.join(worn)
                           + '. Preserve these assignments across angles unless the action shows a transfer.')
            caption = caption.replace('detailed_description:\n','detailed_description:\n'+instruction+'\n',1)
    if image_fallbacks and not endpoint:
        target_text = []
        for fallback in image_fallbacks.values():
            requirements = fallback['requirements']
            if requirements.get('description'):
                from .asset_fallback import enabled as fallback_enabled
                if fallback_enabled(config):
                    target_text.append('Visual continuity: ' + english_direction(requirements['description']) + '.')
            holder = fallback_subjects.get(fallback['asset_id'], 'the specified character')
            for field, direction_prefix in (('holding', f'Show {holder} holding '),
                                            ('present', 'Show '), ('absent', 'Keep out of frame: ')):
                for target in requirements.get(field, []):
                    if not re.search(r'[\u3400-\u9fff]', target) and not (silent and dialogue_integrity.silent_speech_cue(target)):
                        if field == 'present' and f'{holder}: {target}' in worn:
                            continue
                        if field=='present' and fallback.get('mode')=='omitted' and fallback.get('prop_name'):
                            target_text.append(prop_condition(fallback['prop_name'],target))
                        else:
                            target_text.append(direction_prefix + english_direction(target) + ' during the specified action.')
            if requirements.get('empty_hands'):
                target_text.append(f'Show {holder} with empty hands during the specified action.')
        if target_text:
            context = ' '.join(dict.fromkeys(target_text))
            if text_only:
                caption = caption.replace('[Shot 1] ', '[Shot 1] ' + context + ' ', 1)
            else:
                caption = caption.replace('detailed_description:\n', 'detailed_description:\n'
                                          + context + '\n', 1)
    if clip.get('endpoint_route_recovery') and silent and production_camera.contract(clip).get('action_type') == 'reference_action':
        foley = production_camera.clean(clip['endpoint_route_recovery']['original_contract']['sound'])
        caption = caption.replace('Quiet, physically justified scene ambience and foley.', foley, 1)
    if not endpoint and not cuts and not (coverage and lines) and any(r.get('shot_camera_requirement') for r in refs):
        caption = caption.replace('detailed_description:\n', 'detailed_description:\n'
            'Frame the viewing character from behind one shoulder, with the object of attention visible beyond it. ', 1)
    if native:
        caption=caption.replace(SILENT_POLICY,sound_stage.SILENT).replace(SPEECH_WINDOW_SOUND,sound_stage.TIMED)
    if config.get("studio_sound_design") and cinematic and coverage and not endpoint:
        from .production_sound import design
        caption=design(caption,clip,config,native,table)
    if extra:
        caption=paired.label_forms(caption,extra,subjects)
        for v in extra.values():
            caption=caption.replace('Render one instance of this person.', 'Keep one instance per assigned form.').replace('or simultaneous copies.', 'or extra copies beyond the assigned forms.')
    caption = film_style_policy.inject(caption,style)
    if coverage and lines and dialogue_integrity.REPORTED.search(without_spoken_text(caption)):
        raise ValueError('Reported speech leaked into a visual instruction. Use physical actions only.')
    if dialogue_texts(caption) != [normal(x['text']) for x in lines]:
        raise ValueError('Canonical dialogue occurrences changed during compilation')
    if re.search(r'[\u3400-\u9fff]',re.sub(r'<d>.*?</d>','',caption,flags=re.S)):
        raise ValueError('Unspoken Chinese metadata leaked into final H3 caption')
    record = {'version': VERSION, 'source_event_sha256': digest(clip), 'render_spec_sha256': digest(direction),
              'caption_sha256': hashlib.sha256(caption.encode()).hexdigest(), 'cast_sha256': digest(cast),
              'ordered_references': [{'id': r['id'], 'kind': r['kind'], 'label': r['h3_label'], 'sha256': r['sha256']} for r in refs],
              'speaking_bindings': table, 'character_stage_bindings': deepcopy(clip.get('character_stage_bindings', {})),
              'source_action_state_targets': {'action_beats':deepcopy(clip.get('action_beats', [])), 'state_checkpoints':deepcopy(clip.get('state_checkpoints', {}))}, **({'sound_bindings':sounds} if sounds else {}),
              **({'dialogue_integrity_version':dialogue_integrity.VERSION,'visual_direction_audit':direction_audit} if direction_audit is not None else {})}
    if extra:record['additional_visual_instances']=extra
    if native:
        record['native_cue']=native
    if style:
        record['film_visual_style'] = deepcopy(style)
    if names:
        record['screen_names'] = deepcopy(names)
        record['visual_role_bindings'] = character_names.rows(names,subjects,actual_images)
    if silent:
        record['nonverbal_policy'] = SILENT_POLICY_VERSION
    if cinematic:
        record['h3_prompt_profile'] = CINEMATIC_PROMPT_PROFILE
        if speech:
            record['speech_window_policy'] = SPEECH_WINDOW_POLICY
            if has_gesture:
                record['silent_gesture_policy']='post_line'
    if image_fallbacks:
        record['reference_image_fallbacks'] = list(image_fallbacks.values())
    if cuts:
        record['camera_segments'] = [{'start_frame': start, 'end_frame': end, **cut}
            for cut, (start,end) in zip(cuts, clip_structure.frame_ranges(cuts, clip['seconds']))]
    if endpoint:
        record['mechanical_endpoints'] = [[r['id'],r['frame_index'],r['sha256']] for r in refs]
    return caption, record


def validate(caption, clip, references, config, record, *, allow_original_legacy=False, film_style=None):
    cast = config['generation_contract']['cast']
    lines = scripted(clip)
    if any(not cast.get(line['speaker'], {}).get('voice_asset_id') for line in lines):
        raise Pending('A scripted speaker lacks a canonical voice asset; do not submit H3')
    if clip.get('endpoint_route_recovery') and any(
            not Path(r['path']).is_file() or sha(r['path']) != r['sha256'] for r in references):
        raise Pending('Recovered shot reference bytes changed before submission')
    if production_camera.route(clip,config)=='fl2va':
        if not production_camera.matches(clip,references) or any(not Path(r['path']).is_file() or sha(r['path'])!=r['sha256'] for r in references):
            raise Pending('Mechanical shot first/last input is missing, reordered or changed on disk')
    expected = [{'id': r['id'], 'kind': r['kind'], 'label': r['h3_label'], 'sha256': r['sha256']} for r in reference_labels(references)]
    permitted={VERSION,LEGACY} if allow_original_legacy else {VERSION}
    if (not isinstance(record, dict) or record.get('version') not in permitted or record.get('ordered_references') != expected
            or record.get('caption_sha256') != hashlib.sha256(caption.encode()).hexdigest()
            or record.get('source_event_sha256') != digest(clip)
            or record.get('cast_sha256') != digest(cast)
            or dialogue_texts(caption) != [normal(x['text']) for x in lines]):
        raise Pending('Final cast/reference/speech binding changed; do not submit H3')
    if not allow_original_legacy:
        try:
            expected_style = (film_style_policy.normalize(film_style,config.get('source_text_sha256'))
                              if film_style is not None else film_style_policy.resolve(config))
            recorded_style = film_style_policy.normalize(record.get('film_visual_style'),config.get('source_text_sha256'))
            if expected_style is not None and recorded_style != expected_style:
                raise ValueError('Final H3 prompt differs from the approved whole-film visual style')
            film_style_policy.check_caption(caption,expected_style or recorded_style)
            names = character_names.for_clip(clip,cast)
            if names is not None:
                if record.get('screen_names') != names or record.get('visual_role_bindings') != character_names.expected_rows(clip,references,config,names):
                    raise ValueError('Visual actor names differ from their frozen source and actual image bindings')
                character_names.check_caption(caption,record['visual_role_bindings'])
            elif record.get('screen_names') is not None or record.get('visual_role_bindings') is not None:
                raise ValueError('Visual actor names lack a frozen source authority')
        except ValueError as exc:
            raise Pending(str(exc)) from exc
    if record.get('reference_image_fallbacks', []) != clip.get('reference_image_fallbacks', []):
        raise Pending('Compiled reference fallback differs from the shot receipt')
    cinematic = record.get('h3_prompt_profile') == CINEMATIC_PROMPT_PROFILE
    if production_story.enabled(config) and not cinematic and not allow_original_legacy:
        raise Pending('New studio requests need a cinematic prompt receipt; reconcile the original operation')
    anchored = production_camera.enabled(config) and production_camera.is_anchored(references)
    if cinematic or not allow_original_legacy:
        from . import paired
        labels=reference_labels(references)
        primary={r['role']:r for r in record.get('visual_role_bindings',[])}
        omitted={r['asset_id'] for r in clip.get('reference_image_fallbacks',[]) if r.get('mode')=='omitted'}
        stages=clip.get('character_stage_bindings',{})
        count=len(primary)+sum(stages.get(role,spec).get('image_asset_id') in omitted for role,spec in cast.items())
        extra=paired.instances(clip,labels,primary or stages,count if primary else None)
        if extra!=record.get('additional_visual_instances',{}):
            raise Pending('Additional stage reference changed before dispatch')
        voices = {ref['id']: ref for ref in labels if ref['kind'] == 'audio'}
        rows = record.get('speaking_bindings', [])
        if len(rows) != len(lines):
            raise Pending('A literal line has no dispatch-time speaker binding')
        vocal_ids = {role: f'S{i}' for i, role in enumerate(dict.fromkeys(line['speaker'] for line in lines), 1)}
        prior_end = 0
        source_timeline = clip.get('dialogue_timeline') or []
        for index, (line, row) in enumerate(zip(lines, rows)):
            ref = voices.get(row.get('voice_asset_id'), {})
            role = line['speaker']
            if any(v['role']==role for v in extra.values()) and row.get('visibility')!='off_screen':
                expected_instance=paired.choose(line,extra,clip) or primary.get(role) or clip['character_stage_bindings'][role]
                if (row.get('image_asset_id')!=expected_instance['image_asset_id'] or
                    expected_instance.get('subject_label',row['subject_label'])!=row['subject_label']):
                    raise Pending('Speaking form changed before dispatch')
            if (row.get('script_index') != index or row.get('speaker') != role
                    or row.get('canonical_voice_asset_id', row.get('voice_asset_id')) != cast[role]['voice_asset_id']
                    or ref.get('speaker') != role or row.get('voice_sha256') != ref.get('sha256')
                    or row.get('voice_label') != ref.get('h3_label')):
                raise Pending('A literal line no longer matches its speaker and audio reference')
            if cinematic:
                source_window = source_timeline[index] if index < len(source_timeline) else {}
                required = line.get('on_screen_or_offscreen') or source_window.get('on_screen_or_offscreen')
                visibility = binding_timeline.visibility(required) if required else None
                spans = row.get('visibility_segments') if row.get('visibility') == 'segmented' else [row]
                start, end = row.get('start_s'), row.get('end_s')
                if (row.get('vocal_id') != vocal_ids[role]
                        or not all(type(value) in (float, int) for value in (start, end))
                        or not prior_end <= start < end <= clip['seconds'] - .5
                        or not spans
                        or (visibility and any(span.get('visibility') != visibility
                                               for span in spans))):
                    raise Pending('H3 speech no longer matches the approved voice, timing or visibility')
                prior_end = end
    if cinematic and record.get('camera_segments') and not (clip_structure.enabled(config) and clip.get('camera_segments')):
        raise Pending('An unplanned internal cut cannot enter the H3 request')
    if clip_structure.enabled(config) and clip.get('camera_segments'):
        cuts = record.get('camera_segments') or []
        source_cuts = clip_structure.normalize(clip['camera_segments'], clip)
        if (len(cuts) != len(source_cuts) or any(
                (row.get('start_frame'), row.get('end_frame')) != span
                or row.get('speech_lines') != original.get('speech_lines')
                or (not cinematic and caption.count(clip_structure.marker(index, span[0])) != 1)
                for index, (row, original, span) in enumerate(zip(cuts, source_cuts,
                    clip_structure.frame_ranges(source_cuts, clip['seconds'])), 1))):
            raise Pending('Compiled camera cuts changed after the requested intervals were bound')
        try:
            clip_structure.check_speech_windows(clip,source_cuts,record.get('speaking_bindings') or [])
        except ValueError as exc:
            raise Pending('Compiled camera speech windows differ from the approved sequence') from exc
    cinematic_direction = None
    if cinematic:
        try:
            cinematic_direction = check_cinematic_prompt(caption, clip, config, record, referenced=bool(references), anchored=anchored)
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise Pending(str(exc)) from exc
    if record.get('mechanical_endpoints') or anchored:
        if (not production_camera.enabled(config) or production_camera.route(clip,config)!='fl2va' or
                not production_camera.verify_binding(clip,references,record,caption)):
            raise Pending('Endpoint binding changed after compilation; preserve original operation')
    elif not lines and (cinematic or not allow_original_legacy):
        direction = (cinematic_direction if cinematic else
                     caption.partition('\n\ndetailed_description:\n')[2].partition('\n\noverall_soundscape:\n')[0])
        if (record.get('nonverbal_policy') != SILENT_POLICY_VERSION or record.get('speaking_bindings')
                or caption.count(sound_stage.SILENT if record.get('native_cue') else SILENT_POLICY) != 1 or not direction
                or dialogue_integrity.silent_speech_cue(character_names.speech_check_direction(direction,record.get('visual_role_bindings',[])))
                or re.search(r'<\s*/?\s*d\b', caption, re.I)
                or any(r['kind'] == 'video' and r.get('include_audio') for r in references)):
            raise Pending('Nonverbal scene needs a clean H3 prompt and visual-only video references')
        sound_ids = {sound['asset_id'] for sound in record.get('sound_bindings', [])}
        if any(ref['kind'] == 'audio' and ref['id'] not in sound_ids for ref in references):
            raise Pending('Nonverbal scene has an unapproved audio reference')
    for row in record.get('speaking_bindings',[]):
        if row.get('canonical_voice_asset_id'):
            ref=next((x for x in references if x['id']==row['voice_asset_id']),None)
            try:
                if ref is None or voice_lineage.check(ref,config['generation_contract']['cast'][row['speaker']]['voice_asset_id'],row['speaker'])!=row.get('voice_lineage_authority'):raise ValueError('Voice lineage differs from compiled binding')
            except (ValueError,OSError,KeyError) as exc:
                raise Pending('Voice clone lineage changed before H3 submission: '+str(exc)) from exc
    for sound in record.get('sound_bindings',[]):
        ref=next((r for r in references if r['id']==sound['asset_id']),None)
        a=sound['authority']
        if ref is None or ref.get('sound_reference_authority')!=a or sha(a['path'])!=a['sha256']:
            raise Pending('Background audio authority changed before generation')
    for ref in references:
        if sha(ref['path']) != ref['sha256']:
            raise Pending('Reference bytes changed after canonical binding')
    return True


def admit_gpu(store, physical, config=None):
    import subprocess
    config=config or {}
    if not task_parameters.admission(config,physical):
        raise Pending('Worker device is outside its explicit physical GPU authorization',status='awaiting_resource')
    target=str(physical)
    try:
        free = int(subprocess.check_output(['nvidia-smi','-i',target,'--query-gpu=memory.free','--format=csv,noheader,nounits'],timeout=15).decode().strip())
        compute = subprocess.check_output(['nvidia-smi','-i',target,'--query-compute-apps=pid','--format=csv,noheader,nounits'],timeout=15).decode().strip()
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise Pending(f'GPU{target} admission unavailable: '+str(exc),status='awaiting_resource') from exc
    if free < 79000 or compute:
        raise Pending(f'GPU{target} waiting for >=79000MiB free and no compute processes; free={free}MiB',status='awaiting_resource')
    store.event('repair_gpu_admitted',physical_gpu=int(target),free_mib=free)
