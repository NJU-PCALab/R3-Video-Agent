"""Scene-scoped shooting plans with measured frame budgets and literal dialogue ownership."""
from copy import deepcopy
import math
import json
import re
from . import binding_contract, character_stages, clip_structure, director_plan, production_camera, character_names
from .binding_timeline import visibility
from .storage import Pending, VIDEO_MAX_SECONDS, VIDEO_MAX_FRAMES, read
from .production_story import nonempty


SCRIPT_RULES = """
Trace each important turn from a character's private goal through a visible choice to the
other person's changed tactic. Establish a game rule before the move and the move before
the concession. Give recurring gestures a different consequence on return. Preserve the
point of departure, travel direction and destination across scene changes. For a near miss
write the shrinking gap and recoil, not a collision or two static poses. Replace redundant
explanations with a change in behavior. Do not add new events to pad a time budget.
Write a filmable screenplay, respecting any scenes and timings fixed by the source. Each scene has
title, purpose, action, change, and dialogue:[{speaker,text,delivery}]. In purpose put the scene's
point of view and what the audience needs to understand. Build action around a character decision,
discovery, or response. Describe what the audience can see or hear and make the resulting change
in knowledge, intention, or physical state playable. Start on a concrete incident or an unusual
physical detail that raises a question. Give the viewpoint character a visible short-term goal,
an obstacle that changes their tactic, and a choice with a consequence that carries forward.
Plant a specific action or object early and pay off its changed meaning later. Build revelations
through what characters do and notice before restating them in dialogue. Spend screen time on
the choice and its reaction; compress travel and repeated explanation. Work within the supplied
story, stakes, literal dialogue and ending. Leave framing and cuts to the director.
Make each scene inherit a concrete unresolved consequence. In action, separate what a character
attempts from what actually happens; in change, show who can see or hear that result and how it
alters their next choice. A promise, receipt or departure proves only that specific event.
Maintain the physical limits of damaged tools and each person's access to information. Let a
refusal, concession or joke change what the other person does. A quiet response can carry the
turn. End on the last observable consequence the brief promises. Preserve ambiguity if requested.
Only use supplied speaker names. Give each line a dramatic purpose and space for natural delivery.
Keep literal words in dialogue and physical behavior in action. If the source supplies literal
dialogue, preserve the speaker, words and order. A listener's silent reaction stays in action.
For source-required speaking visibility set on_screen_or_offscreen to "on_screen" or "off_screen".
Establish the source of off-screen lines. Omit the field when the director can choose coverage.
Favor speakable contemporary language unless the brief requires another register.
Give each scene a positive numeric seconds field for its ideal duration. Plan enough events and playable choices for the full target.
"""


def adapt_input(doc, *, cast=None, assets=None):
    """Lossless shape changes only. Registry misses/ambiguity reach normal validators."""
    doc=deepcopy(doc)
    def exact(value,registry):
        if not isinstance(value,str) or value in registry:return value
        matches=[k for k in registry if isinstance(k,str) and k.strip()==value.strip()]
        return matches[0] if len(matches)==1 else value
    if cast is not None and isinstance(doc.get('scenes'),list):
        for scene in doc['scenes']:
            if not isinstance(scene,dict):continue
            lines=scene.get('dialogue')
            if isinstance(lines,dict) and 'speaker' in lines and 'text' in lines:
                lines=scene['dialogue']=[lines]
            if isinstance(lines,list):
                for line in lines:
                    if isinstance(line,dict) and 'speaker' in line:
                        line['speaker']=exact(line['speaker'],cast)
    if assets is not None and isinstance(doc.get('clips'),list):
        for clip in doc['clips']:
            if not isinstance(clip,dict):continue
            ids=clip.get('line_ids')
            if type(ids) is int:ids=[ids]
            if isinstance(ids,list):
                clip['line_ids']=[int(i) if isinstance(i,str) and re.fullmatch(r'[1-9][0-9]{0,3}',i.strip()) else i for i in ids]
            refs=clip.get('asset_ids')
            if isinstance(refs,str) and exact(refs,assets) in assets:refs=[refs]
            if isinstance(refs,list):clip['asset_ids']=[exact(i,assets) for i in refs]
            needs=clip.get('asset_requirements')
            if isinstance(needs,dict):
                keys=[exact(i,assets) for i in needs]
                if len(set(keys))==len(keys):clip['asset_requirements']=dict(zip(keys,needs.values()))
                for req in needs.values():
                    if not isinstance(req,dict):continue
                    for key in ('present','absent','holding'):
                        item=req.get(key)
                        if isinstance(item,str) and item.strip() and item.casefold().strip() not in ('none','null','false','n/a') and not re.search('[,;，；]',item):
                            req[key]=[item]
    return doc

from functools import lru_cache

def check_script(doc,cast):
    # Preserve cast order. Only memoize successful validation of an exact JSON input.
    try:key=json.dumps([doc,cast],ensure_ascii=False,allow_nan=False)
    except (ValueError,TypeError):return _admit_script(doc,cast)
    return deepcopy(_checked_script(key))

@lru_cache(maxsize=4)
def _checked_script(key):
    return _admit_script(*json.loads(key))

def _admit_script(doc,cast):
    scenes=doc.get("scenes") if isinstance(doc,dict) else None
    if not isinstance(scenes,list) or not scenes or len(scenes)>16:
        raise ValueError("A screenplay needs a finite ordered list of filmable scenes.")
    doc=adapt_input(doc,cast=cast)
    scenes=doc['scenes']
    # Report all invalid owners at once, without ever guessing a new owner.
    allowed = [n for n,r in cast.items() if not isinstance(r,dict) or 'voice_asset_id' not in r or r['voice_asset_id']]
    bad = []
    for si,scene in enumerate(scenes,1):
        if not isinstance(scene,dict) or not isinstance(scene.get('dialogue'),list):
            continue
        for li,line in enumerate(scene['dialogue'],1):
            who = line.get('speaker') if isinstance(line,dict) else None
            if not isinstance(who,str) or who not in allowed or not nonempty(line.get('text')):
                bad.append([si,li,who if isinstance(who,str) else None])
    if bad:
        raise ValueError("Every line needs a known speaker and literal text. A silent cast role cannot own a screenplay line. "
                         "Allowed speakers only: "+json.dumps(allowed,ensure_ascii=False)+
                         ". Invalid [scene, line, speaker] (1-based): "+json.dumps(bad,ensure_ascii=False))
    admitted = []
    for s in scenes:
        if not isinstance(s,dict) or not nonempty(s.get("action")) or not isinstance(s.get("dialogue"),list):
            raise ValueError("Each scene needs an action string and an explicit dialogue list.")
        for line in s["dialogue"]:
            if line.get('on_screen_or_offscreen'):
                visibility(line['on_screen_or_offscreen'])
        # Copy at writer admission. A read-only validation of a cached screenplay
        # must not change the budget that an earlier director request already used.
        estimate = s.get('seconds_estimate')
        if 'seconds' not in s and type(estimate) in (int, float) and math.isfinite(estimate) and estimate > 0:
            s = {**s, 'seconds': estimate}
        admitted.append(s)
    return {**doc, 'scenes': admitted}


def normalize_library(doc,cast):
    """Normalize explicit voice-design aliases using the story's registered identity."""
    out=deepcopy(doc)
    out['screen_names'] = character_names.resolve(cast,out.get('screen_names'))
    # Resolve descriptive image roles once, using the registered cast ID only.
    # The director and the downstream asset lifecycle must see the same type.
    canonical={v['image_asset_id'] for v in cast.values() if v.get('image_asset_id')}
    for a in out.get('assets',[]):
        if (isinstance(a,dict) and a.get('kind')=='image'
                and a.get('role') in ('character_canonical','canonical_character','character_image')
                and isinstance(a.get('id'),str) and a['id'] in canonical):
            a['role']='character'
    by_voice={x['voice_asset_id']:r for r,x in cast.items() if x.get('voice_asset_id')}
    for a in out.get('assets',[]):
        if not isinstance(a,dict) or a.get('id') not in by_voice: continue
        role=by_voice[a['id']]
        speaker=a.get('speaker',role)
        if speaker!=role:
            supplied=doc.get('screen_names') or {}
            if (not isinstance(speaker,str) or speaker in cast or
                supplied.get(role,cast[role].get('screen_name'))!=speaker or
                out['screen_names'][role]!=speaker):
                raise ValueError('Contradictory speaker for '+a['id'])
            a['speaker']=role
        if a.get('kind') in ('audio','audio/voice_design') and a.get('generator') in (None,'voice_design','canonical_voice') and a.get('role') in ('voice','character_voice'):
            if a.get('reference_asset_id'):raise ValueError('A designed voice cannot have a clone parent.')
            a.update(kind='audio',role='voice',generator='voice_design',speaker=role)
            if a.get('sample_line') and a.get('text') and a['text']!=a['sample_line']:raise ValueError('Conflicting voice sample lines.')
            a.setdefault('text',a.get('sample_line'))
    from .voice_lineage import project_canonical_roles
    return project_canonical_roles(out,{'generation_contract':{'cast':cast}})


def _anchor_first_view(doc,cast):
    # Only before the library is frozen. Never rename an external reference.
    families=doc['character_reference_stages']
    assets={a['id']:a for a in doc['assets']}
    ids=[v['image_asset_id'] for v in cast.values()]
    used=[row.get('image_asset_id') for f in families.values()
          for row in (f['stages'] if isinstance(f,dict) else f)]
    for role,f in families.items():
        key=cast[role]['image_asset_id']
        if not isinstance(f,dict) or f.get('canonical_image_asset_id')!=key:continue
        rows=f['stages']
        if not rows:continue
        placeholder=rows[0]['image_asset_id']==key and type(rows[0].get('candidate_limit')) is int and rows[0]['candidate_limit']==0
        real=rows[int(placeholder):]
        if len(real)<2 or used.count(key)!=int(placeholder):continue
        first=real[0]['image_asset_id']
        if first in ids or used.count(first)!=1 or ids.count(key)!=1:continue
        root,view=assets.get(key,{}),assets.get(first,{})
        if root.get('role')!='character' or view.get('role') not in ('character_stage','character'):continue
        if any(a.get('kind')!='image' or a.get('generator')!='qwen_image' or
               set(a)-{'id','name','kind','role','generator','description','prompt'} for a in (root,view)):continue
        if any(first in str(a) for a in doc['assets'] if a is not view):continue
        if not root.get('description') or not view.get('prompt'):continue
        root['prompt']=root['description']+' Same individual, first appearance: '+view['prompt']
        doc['assets'].remove(view)
        real[0]['image_asset_id']=key
        f['stages']=real
        doc.setdefault('host_view_aliases',{})[first]=key


def admit_library_stages(doc, config):
    if not character_stages.enabled(config):
        return doc
    cast = config['generation_contract']['cast']
    _anchor_first_view(doc,cast)
    images = {asset['id']: asset for asset in doc['assets']
              if asset.get('kind') == 'image' and asset.get('role') == 'character'}
    projected = []
    for role, family in doc['character_reference_stages'].items():
        entries = family.get('stages') if isinstance(family, dict) else family
        character = cast[role]
        canonical = character['image_asset_id']
        image = images.get(canonical, {})
        prompt = image.get('prompt')
        seed = character.get('description')
        if (len(entries) != 1 or entries[0]['image_asset_id'] != canonical or entries[0].get('prompt')
                or not isinstance(prompt, str) or not re.search(r'[\u3400-\u9fff]', prompt)
                or not isinstance(seed, str) or image.get('description') != seed):
            continue
        try:
            seed = binding_contract.english_direction(seed)
        except ValueError:
            continue
        if not re.search(r'[A-Za-z]', seed):
            continue
        # The image description already repeats the registered English appearance.
        # Add only the fixed canonical framing, not a guessed translation of the prompt.
        image['prompt'] = (seed.rstrip('.') + '. One person stands front-facing against a plain neutral '
                           'background, with both hands empty, no handheld props and no other people.')
        projected.append(canonical)
    if projected:
        doc['host_canonical_prompt_projection'] = {
            'image_asset_ids': projected, 'source': 'matching_registered_english_appearance_and_canonical_framing'}
    try:
        # Validate a library before any director call which cannot amend its assets.
        # The full storyboard still owns clip-local age and transition validation.
        character_stages.prepare_plan(doc, config)
    except Pending as exc:
        raise ValueError(str(exc)) from exc
    return doc



# Revision context is creative advice, never imported execution authority.
ASSET_HINT_FIELDS = ('id', 'name', 'kind', 'role', 'generator', 'description', 'prompt',
                     'speaker', 'language', 'text', 'reference_asset_id')


def asset_hints(plan):
    assets = plan.get('assets', []) if isinstance(plan, dict) else []
    return [{field: item[field] for field in ASSET_HINT_FIELDS if isinstance(item.get(field), str)}
            for item in assets if isinstance(item, dict) and isinstance(item.get('id'), str)]


def revision_shots(previous, scene_id, registered, stage_ids):
    """Keep prior creative coverage, stripping only bindings absent from this library."""
    list_refs = {'asset_ids', 'exclude_reference_ids', 'offscreen_only_asset_ids', 'sound_asset_ids'}
    map_refs = {'asset_requirements', 'reference_views'}
    single_refs = {'start_asset_id', 'end_asset_id', 'first_frame_id', 'last_frame_id',
                   'reference_asset_id', 'music_asset_id'}
    descriptions = {item['id']: item.get('description') or item.get('name') for item in asset_hints(previous)}

    def clean(value):
        if isinstance(value, list):
            return [clean(item) for item in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for field, item in value.items():
            if field == 'character_stage_bindings':
                continue  # Host-generated authority must come from this stage's library.
            if field in list_refs and isinstance(item, list):
                out[field] = [ident for ident in item if isinstance(ident, str) and ident in registered]
            elif field in map_refs and isinstance(item, dict):
                out[field] = {ident: clean(rule) for ident, rule in item.items() if ident in registered}
            elif field == 'voice_reference_ids' and isinstance(item, dict):
                out[field] = {role: ident for role, ident in item.items() if isinstance(ident, str) and ident in registered}
            elif field in single_refs and isinstance(item, str):
                if item in registered:
                    out[field] = item
            elif field == 'character_states' and isinstance(item, dict):
                out[field] = {role: clean(state) for role, state in item.items()
                              if isinstance(state, dict) and state.get('stage') in stage_ids.get(role, [])}
            elif field in ('present', 'absent', 'holding') and isinstance(item, list):
                # An old prop key used as a noun keeps its state meaning, not stale authority.
                out[field] = [descriptions.get(text) or text if isinstance(text, str) and text not in registered else text
                              for text in item]
            else:
                out[field] = clean(item)
        return out

    return [clean(row) for row in (previous or {}).get('clips', [])
            if isinstance(row, dict) and row.get('scene_id') == scene_id]


def registered_id_problem(unknown, allowed, *, kind='asset'):
    return ('Unknown ' + kind + ' IDs ' + json.dumps(unknown, ensure_ascii=False) + '. '
            'Allowed registered ' + kind + ' IDs: ' + json.dumps(list(allowed), ensure_ascii=False) + '. '
            'Use the current frozen library; editor hints and previous shots cannot declare new IDs.')


def library(agent,script,*,direction='',previous=None):
    cast=agent.config["generation_contract"]["cast"]
    family_budget=agent.config["character_reference_policy"].get("max_candidates_per_character",2)
    if type(family_budget) is not int or family_budget<1:
        raise ValueError("Character image family allowance must be a positive integer.")
    stable_limit=min(2,family_budget)
    if isinstance(previous,dict) and previous.get('screen_names') is not None:
        cast=character_names.named_cast(cast,character_names.resolve(cast,previous['screen_names']))
    prompt="""Create only a shared asset registry and character reference stages for this entire screenplay. No clips.
Return assets:[{id,name,kind,role,generator,description,prompt,...}], character_reference_stages, and optional screen_names:{exact_canonical_role:short_unique_English_actor_name}.
Preserve any stored cast.screen_name exactly. Names label existing actors only; never add a cast member or use them as dialogue.
The frozen screen_names map will be the visual-name authority for every scene. Use it consistently in physical directions.
The editor_direction applies here too: declare any necessary recurring prop/environment state before scene planning.
Previous registered asset hints are creative context only. Preserve useful existing IDs when their identity and state
remain the same; distinguish genuinely different necessary states within the same bounded registry. Do not invent
extra assets just to copy an old ID. Canonical cast IDs and authorized stage/candidate budgets remain unchanged.
Use EXACT canonical actor image/voice IDs and names. Images have kind image and generator qwen_image.
Canonical portraits show one person alone against neutral background wearing stable clothes, BOTH HANDS EMPTY,
no story props or other people. Use an empty environment reference and at most three recurring story props.
All canonical and age-stage character image prompts and appearance descriptions must be in English.
The literal voice sample text and canonical speaker names stay in their original language.
Locations have role scene, props role prop. Distinct states of one prop may be marked separately if necessary.
Return each voice as {kind:'audio',role:'voice',generator:'voice_design',speaker:exact_cast_name,language:'Chinese',text:one natural sample line,description:voice quality}. Never combine the kind and generator fields.
Do not declare music or video. Use character_reference_stages:{role:{canonical_image_asset_id,stages:[{id,image_asset_id,description,candidate_limit}]}}. Use the canonical image ID itself for the first actual appearance, never an extra base row. Each further appearance needs its own unique image ID declared in assets as a character image. Prefix stage IDs by person; no ID reuse. Use one stable stage per role unless a visible appearance change is required by the screenplay.
Provide id, image_asset_id, and description in English. Preserve authorized stage policy."""
    policy=agent.config['character_reference_policy']
    if character_stages.independent(policy):
        prompt+=f"\nDeclare only needed distinct appearances (up to {policy['max_stages_per_character']}). Each has its own independent candidate_limit:{policy['max_candidates_per_stage']}. Do not split or sum slots between appearances. The host stops on acceptance."
    else:
        prompt += (f"\nThe supplied family allowance is {family_budget} total image candidates per person across all stages and versions. "
            f"For exactly one stable canonical stage, explicitly set candidate_limit:{stable_limit}; do not omit the field. "
            "This is a maximum. Generate another candidate only if needed, and stop when an accepted image exists. "
            "For multiple genuinely required stages, reserve at least one candidate for each, at most two per stage, "
            "and keep their sum within the supplied family allowance. A two-slot family with two stages uses 1+1. "
            "Never merge distinct required stage IDs, add stages to spend unused slots, increase the family allowance, "
            "or change an already frozen allocation.")
    def valid(doc):
        doc=normalize_library(doc,cast)
        assets=doc.get("assets");stages=doc.get("character_reference_stages")
        if not isinstance(assets,list) or not isinstance(stages,dict) or set(stages)!=set(cast):
            raise ValueError("Return explicit assets and stage families for all exact cast names.")
        ids=[a.get("id") for a in assets if isinstance(a,dict)]
        if len(ids)!=len(assets) or not all(nonempty(i) for i in ids) or len(set(ids))!=len(ids):
            raise ValueError("Give assets unique IDs.")
        need={x for v in cast.values() for x in (v["image_asset_id"],v["voice_asset_id"]) if x}
        if not need.issubset(ids) or not any(a.get("role")=="scene" for a in assets):
            raise ValueError("Missing canonical cast asset or common scene image.")
        for role,family in stages.items():
            entries=family.get('stages') if isinstance(family,dict) else family
            if not isinstance(entries,list) or not entries or any(not isinstance(x,dict) or not nonempty(x.get('id')) or x.get('image_asset_id') not in ids or not nonempty(x.get('description')) for x in entries):
                raise ValueError('Malformed character stage family for '+role)
        return admit_library_stages(doc, agent.config)
    raw=agent.artifact("shooting_library",lambda:agent.models.json("director/library",prompt,
            {"screenplay":script,"cast":cast,"stage_policy":agent.config["character_reference_policy"],
             "editor_direction":direction,"previous_registered_asset_hints":asset_hints(previous)},
            max_tokens=4400,validate=valid))
    return valid(raw)


def line_seconds(line):
    text=line["text"]
    chars=len(re.findall(r"[\u3400-\u9fff]",text));words=len(re.findall(r"[A-Za-z0-9]+",text))
    pauses=len(re.findall(r"[，。！？、；,.!?;]",text))
    return chars/4.8 + words/2.65 + pauses*.11


def seconds_number(x, field, limit=20, *, where='Shot'):
    if type(x) not in (int,float) or not math.isfinite(x) or x < 0:
        raise ValueError(f"{where}: {field} must be a finite, nonnegative number of seconds; got {x!r}.")
    if x > limit:
        raise ValueError(f"{where}: {field}={x:g}s exceeds the {limit:g}s clip limit on its own. "
                         "Check the screenplay's elapsed times and overlaps. If the performance needs that time, "
                         "split it at a visible beat; keep the action, its outcome, and all literal lines.")
    return float(x)


def physical_exit(value):
    # A small closed vocabulary of editorial theme labels; never infer the
    # content of an action, title, speaker, object, or ambiguous instruction.
    if not isinstance(value,str):
        return value
    m=re.fullmatch(r"(.{12,}),\s+(?:leading|transitioning) into the next scene of "
                   r"(?:(?:resolving|untying|exploring|overcoming) )?"
                   r"(?:(?:a|the|their|his|her|our|old|longstanding|long-standing|decade-long) *){0,4}"
                   r"(?:心结|误会|亲情|友情|和解|隔阂|矛盾|遗憾|内疚|愧疚)[.。]?",value,re.I)
    if m and m[1].isascii() and len(m[1].split())>=5:
        return m[1]
    return value


def physical_english(text,cast):
    """Expand known cast names and a camera-ready prop alias in otherwise English directions."""
    if not isinstance(text,str):return text
    parts=re.split(r'("[^"]*"|“[^”]*”|「[^」]*」)',text)
    for n in range(0,len(parts),2):
        v=parts[n]
        for role,spec in sorted(cast.items(),key=lambda kv:-len(kv[0])):
            if role not in v or not re.search(r'[A-Za-z]',v):continue
            name=spec.get('screen_name')
            if not name:
                name=re.split(r' with |,',spec.get('description',''),maxsplit=1)[0].strip().rstrip('.')
                if name:name='the '+name
            if name and name.isascii():v=v.replace(role,name)
        parts[n]=re.sub(r'(?i:USB|U)盘', 'USB drive',v)
    return ''.join(parts)


BACKGROUND_EXTRAS = frozenset((
    '群演', '群众', '围观群众', '围观市人', '围观者', '路人',
    'crowd', 'extras', 'onlookers', 'passersby',
))


def background_extra(role, cast):
    if not isinstance(role, str) or role in cast:
        return False
    normalized = re.sub(r'\s*[（(](?:背景|群演|background|extra)[）)]\s*$', '', role.strip(),
                        flags=re.IGNORECASE)
    return normalized.casefold() in BACKGROUND_EXTRAS


def canonicalize_coverage_roles(row, names):
    """Use only exact aliases from the current film's frozen actor table."""
    def role_list(owner, field):
        roles = owner.get(field)
        if isinstance(roles, list):
            resolved = [names.get(value, value) if isinstance(value, str) else value for value in roles]
            if resolved != roles and all(isinstance(value, str) for value in resolved) and len(set(resolved)) != len(resolved):
                raise ValueError('A coverage role must not be repeated by both its canonical name and screen name.')
            owner[field] = resolved

    for field in ('visible_roles', 'offscreen_voice_only_roles'):
        role_list(row, field)
    segments = row.get('camera_segments')
    if isinstance(segments, list):
        for segment in segments:
            if isinstance(segment, dict):
                role_list(segment, 'visible_roles')
    states = row.get('character_states')
    if isinstance(states, dict):
        resolved = {names.get(value, value): state for value, state in states.items()}
        if len(resolved) != len(states):
            raise ValueError('A character state must have a single canonical owner.')
        row['character_states'] = resolved


def admit_states(row,stage_ids):
    states=row.get('character_states')
    if not isinstance(states,dict):return
    for role,item in states.items():
        if not isinstance(item,str):continue
        key,sep,wardrobe=item.partition(',')
        if key.strip() not in stage_ids.get(role,()):continue
        state={'stage':key.strip()}
        if sep:state['wardrobe']=wardrobe.strip()
        states[role]=state


def normalize_coverage_fields(row, cast, aliases=None):
    """Keep named actors distinct from unspeaking extras and unpack explicit coverage."""
    staging = row.get('render_spec')
    if isinstance(staging, dict):
        for field in ('camera_contract', 'camera_segments', 'generation_group'):
            if field in staging:
                if field in row and row[field] != staging[field]:
                    raise ValueError('Conflicting top-level and render_spec value for ' + field)
                row[field] = staging.pop(field)
    if aliases:
        canonicalize_coverage_roles(row, aliases)
    declared = row.get('visible_roles')
    if isinstance(declared, list):
        extras = [role for role in declared if background_extra(role, cast)]
        row['visible_roles'] = [role for role in declared if not background_extra(role, cast)]
        segments = row.get('camera_segments')
        if isinstance(segments, list):
            for shot in segments:
                if isinstance(shot, dict) and isinstance(shot.get('visible_roles'), list):
                    extras.extend(role for role in shot['visible_roles'] if background_extra(role, cast))
                    shot['visible_roles'] = [role for role in shot['visible_roles'] if not background_extra(role, cast)]
        if extras:
            row['background_extras'] = list(dict.fromkeys([*row.get('background_extras', []), *extras]))

    # Keep the runtime contract clip-local. An exact, complete sequence of scene
    # IDs describes the same occurrences and can be translated without guessing.
    segments = row.get('camera_segments')
    ids = row.get('line_ids', [])
    if not isinstance(segments, list) or not isinstance(ids, list) or not ids:
        return
    if any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
        return  # timing() reports invalid or repeated screenplay occurrences.
    if not all(isinstance(c, dict) and isinstance(c.get('speech_lines'), list) for c in segments):
        return
    assigned = [n for c in segments for n in c['speech_lines']]
    if (all(type(n) is int for n in assigned) and assigned == ids
            and assigned != list(range(1, len(ids) + 1))):
        local = {scene_id: position for position, scene_id in enumerate(ids, 1)}
        for c in segments:
            c['speech_lines'] = [local[n] for n in c['speech_lines']]


def admit_beats(row):
    """Pair unambiguous adjacent action/result objects; preserve the order and literal text."""
    beats=row.get('director_beats')
    if not isinstance(beats,list) or not beats or not all(isinstance(x,dict) for x in beats):
        return
    if len(beats)==1 and set(beats[0]) in ({'action'},{'result'}):
        spec=row.get('render_spec')
        if not isinstance(spec,dict):return
        field,key=('result','closing') if 'action' in beats[0] else ('action','action')
        if nonempty(spec.get(key)) and spec[key] not in beats[0].values():
            row['director_beats']=[{**beats[0],field:spec[key]}]
        return
    packed=[]
    i=0
    while i<len(beats):
        if set(beats[i])=={'action'} and i+1<len(beats) and set(beats[i+1])=={'result'}:
            packed.append({**beats[i],**beats[i+1]})
            i+=2
        elif {'action','result'}<=set(beats[i]):
            packed.append(beats[i]);i+=1
        else:
            return
    row['director_beats']=packed


def trim_reactions(result, excess):
    # A second timing pass enforces all original speech, action and camera floors.
    # Never speed up an utterance or change a speaker, event, or overlap instruction.
    spare=[]
    for row,words,low,_,_ in result:
        tm=row['timing']
        available=0
        if (words and not row.get('camera_segments') and not (row.get('render_spec') or {}).get('camera_segments')
                and not row.get('key_action') and not row.get('opening_payoff')):
            available=max(0,min(low-96,math.floor(tm['reaction_s']*24)-30))
        spare.append(available)
    total=sum(spare)
    if not 0<excess<=total:
        return None
    revised=[];available=used=0
    for (row,*_),part in zip(result,spare):
        available+=part
        share=round(excess*available/total)-used
        used+=share
        new=deepcopy(row)
        if share:
            tm=new['timing']
            tm['reaction_s']=(math.floor(tm['reaction_s']*24)-share)/24
        revised.append(new)
    return revised


def timing(shots,scene,target,*,flex_frames=0,multishot=False,brisk=False,fit_scene=False,film_window=None):
    """Minimum comes from action, speech and reaction. Only declared readable holds absorb slack."""
    result=[];lines=scene["dialogue"];covered=[]
    for clip_index, row in enumerate(shots, 1):
        tm=row.get("timing")
        if not isinstance(tm,dict) or not nonempty(tm.get("cut_reason")):
            raise ValueError("Explain the cut and price action/reaction/optional hold separately.")
        indices=row.get("line_ids",[])
        literal=row.get('dialogue')
        if literal and not indices:
            raise ValueError("A shot containing literal dialogue needs its source line IDs.")
        if not isinstance(indices,list) or any(type(i)!=int or not 1<=i<=len(lines) for i in indices):
            raise ValueError("Use only integer line_ids from the scene script.")
        covered.extend(indices)
        utterances=[deepcopy(lines[i-1]) for i in indices]
        for line in utterances:
            line.setdefault("on_screen_or_offscreen","on_screen")
        audible=sum(line_seconds(l) for l in utterances)+max(0,len(utterances)-1)*.18
        where = f"Clip {clip_index} ({row.get('title') or 'untitled'})"
        action=seconds_number(tm.get("action_s"),"action_s",VIDEO_MAX_SECONDS,where=where)
        reaction=seconds_number(tm.get("reaction_s"),"reaction_s",VIDEO_MAX_SECONDS,where=where)
        handle=min(VIDEO_MAX_SECONDS,seconds_number(tm.get("hold_s",0),"hold_s",float("inf"),where=where))
        overlap=tm.get("speech_over_action")
        if type(overlap) is not bool:
            raise ValueError("Set speech_over_action true or false.")
        essential=(max(action,audible) if overlap else action+audible)+reaction
        minimum=max(96,math.ceil(24*(essential+(.35 if utterances else 0))))
        if multishot:
            nested = row.get('render_spec')
            segments = row.get('camera_segments')
            if segments is None and isinstance(nested, dict):
                segments = nested.get('camera_segments')
            # A single explicitly described setup uses the ordinary whole-shot
            # timing. Its declared speaker/visibility is checked at admission.
            single = isinstance(segments, list) and len(segments) == 1
            layout = None if single else clip_structure.speech_layout(segments, utterances)
            if layout is not None:
                minimum=max(minimum,sum(frames for _, frames in layout))
        if minimum>VIDEO_MAX_FRAMES:
            raise ValueError(f"{where} needs {minimum/24:.2f}s including the action, speech, reaction and any cut windows; "
                             f"the maximum is {VIDEO_MAX_SECONDS}s. Repartition the action and dialogue across more shots.")
        upper=min(VIDEO_MAX_FRAMES,minimum+round(handle*24))
        result.append((row,utterances,minimum,upper,audible))
    if covered!=list(range(1,len(lines)+1)):
        raise ValueError("Cover each screenplay line exactly once in original order; got "+str(covered))
    mandatory=sum(r[2] for r in result);capacity=sum(r[3]-r[2] for r in result)
    if fit_scene and mandatory>target+flex_frames:
        revised=trim_reactions(result,mandatory-target)
        if revised is not None:
            return timing(revised,scene,target,flex_frames=flex_frames,multishot=multishot,brisk=brisk,film_window=film_window)
    if film_window is not None:
        floor=max(film_window[0],mandatory)
        ceiling=min(film_window[1],mandatory+capacity)
        if floor>ceiling:
            raise ValueError(f'Scene playable interval {mandatory/24:.2f}–{(mandatory+capacity)/24:.2f}s cannot fit '
                             f'film remainder {max(0,film_window[0]/24):.2f}–{film_window[1]/24:.2f}s. '
                             'Repartition the same dialogue and actions. Do not invent holds.')
        target=min(max(target,floor),ceiling)
    elif mandatory - flex_frames <= target <= mandatory + capacity + flex_frames:
        target = min(max(target, mandatory), mandatory + capacity)
    if not mandatory<=target<=mandatory+capacity:
        raise ValueError(f"Scene needs {target/24:.2f}s; playable interval is {mandatory/24:.2f}–{(mandatory+capacity)/24:.2f}s "
                         f"for the {len(shots)} submitted clips. The exact target requires at least {math.ceil(target/VIDEO_MAX_FRAMES)} "
                         f"clips at the {VIDEO_MAX_SECONDS}s limit. Return the complete scene, stage its existing beats across enough clips, "
                         "and count holds only where an action or reaction can visibly sustain them.")
    slack=target-mandatory;used=0;span=0;out=[]
    if brisk and capacity and slack:
        from .narrative import allocate
        extra=allocate(result,slack)
    else:
        extra=None
    for row,words,low,high,audible in result:
        span+=high-low
        allocated=round(slack*span/capacity) if capacity else 0
        frames=low+(extra[len(out)] if extra is not None else allocated-used);used=allocated
        out.append({**row,"line_ids":list(row.get("line_ids",[])),"dialogue":words,"seconds":frames/24,"production_timing":{
            **row["timing"],"planned_frames":frames,"minimum_frames":low,"available_frames":high,
            "estimated_dialogue_seconds":round(audible,3),"fps":24}})
    return out


def scene_budgets(scenes,target,locked):
    if locked:
        if len(locked)!=len(scenes) or sum(locked.values())!=target:
            raise ValueError("The locked source schedule must match this screenplay and duration.")
        return [24*i for i in locked.values()]
    weights=[]
    for s in scenes:
        w=s.get("seconds")
        if type(w) not in (int,float) or not math.isfinite(w) or w<=0:
            w=16+sum(line_seconds(l) for l in s["dialogue"])+len(s["action"])/10
        weights.append(w)
    bounds=[round(24*target*sum(weights[:i])/sum(weights)) for i in range(len(weights)+1)]
    return [b-a for a,b in zip(bounds,bounds[1:])]


def coverage_schedule(frames):
    """One feasible envelope for the director, not a new shot-duration authority."""
    minimum = math.ceil(frames / VIDEO_MAX_FRAMES)
    maximum = frames // 96
    if not 1 <= minimum <= maximum:
        return []
    count = min(maximum, max(minimum, round(frames / (24 * 6.7))))
    short, longer = divmod(frames, count)
    return [short + 1] * longer + [short] * (count - longer)


def registered_prop_labels(row, assets):
    """Resolve only a uniquely bound printed label in a physical noun phrase."""
    ids=row.get('asset_ids')
    if not isinstance(ids,list) or not all(isinstance(i,str) for i in ids):return
    props=[assets[i] for i in ids if i in assets and assets[i].get('role')=='prop' and assets[i].get('kind')=='image']
    def resolve(match):
        label,noun=match.groups()
        candidates=[]
        for prop in props:
            name=prop.get('name') or ''
            desc=prop.get('description') or ''
            if not isinstance(name,str) or not isinstance(desc,str):continue
            if not re.fullmatch(r"(?:[A-Za-z][A-Za-z-]* +){1,7}"+re.escape(noun),name,re.I):continue
            if not re.search(r"""['“‘"]"""+re.escape(label)+r"""['”’"]""",desc):continue
            candidates.append(name)
        if len(candidates)!=1:return match[0]
        from .rhythm_board import check_physical
        try:check_physical(candidates)
        except ValueError:return match[0]
        return candidates[0]
    # Normalize inscriptions in visual fields only. Preserve dialogue and registration.
    from .rhythm_board import check_physical, CUE
    def normalize(text):
        if not isinstance(text,str) or CUE.search(text):return text
        def inscription(m):
            label=m.group(1)
            found=[]
            for prop in props:
                name=prop.get('name')
                if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z -]{1,79}',name):continue
                if not re.search(r"""['“‘"]"""+re.escape(label)+r"""['”’"]""",str(prop.get('description',''))):continue
                found.append(name)
            if len(found)!=1:return m[0]
            try:check_physical(found)
            except ValueError:return m[0]
            return 'inscription on the '+found[0]
        out=re.sub(r"""['“‘"]([\u3400-\u9fff]{1,16})['”’"] +(?:character[s]?|inscription|lettering|marking|glyph[s]?|emblem|logo|text|symbol[s]?)\b""",inscription,text,flags=re.I)
        return re.sub(r"""['“‘"]([\u3400-\u9fff]{1,16})['”’"] +(flag|banner|sign|signboard|plaque|label)\b""",resolve,out,flags=re.I)
    for node,keys in ((row,('opening','camera','entry_state')),(row.get('render_spec'),('opening','camera'))):
        if isinstance(node,dict):
            for k in keys:
                if k in node:node[k]=normalize(node[k])
    beats=row.get('director_beats')
    if isinstance(beats,list):
        for beat in beats:
            if isinstance(beat,dict):
                for k in ('action','result'):
                    if k in beat:beat[k]=normalize(beat[k])


def scene_checkpoint(agent, sid, prompt, inputs, make):
    """A scene number is not a direction. Existing signed cards keep their exact clock."""
    digest=binding_contract.digest([prompt,inputs])
    name='shooting_scene_'+sid
    saved=read(agent.s.run/'artifacts'/(name+'.json'))
    if saved is not None and saved.get('direction_digest')!=digest:
        # Do not overwrite earlier planning evidence or reuse a stale physical direction.
        name+='_'+digest[:20]
    result=agent.artifact(name,lambda:dict(make('_'+digest[:20]),direction_digest=digest))
    if result.get('direction_digest')!=digest:
        raise Pending('Scene checkpoint input has changed',status='needs_source_plan')
    return result


def board_clock(agent,scenes,target,locked,*,direction='',previous=None):
    # Script review and the shooting board must price the same scene boundaries.
    budgets=scene_budgets(scenes,target,locked)
    if agent.config.get('director_handoff') and not locked and not previous:
        from . import narrative
        budgets=narrative.pace(scenes,budgets,agent.source,line_seconds)
    from . import rhythm_board, short_form
    from .director_handoff import opening_deadline as fixed_open
    exchange_mode=(not locked and not previous and not direction and agent.config.get('shooting_director')
                   and short_form.active(agent.source,agent.config) and not fixed_open(agent.source)
                   and target>=45 and any(s.get('dialogue') for s in scenes))
    if exchange_mode:
        if all(s.get('dialogue') for s in scenes):
            budgets=rhythm_board.rebalance(scenes,budgets)
        elif not any(read(agent.s.run / 'artifacts' / ('shooting_scene_S'+str(i)+'.json'))
                     for i in (len(scenes)-1,len(scenes))):
            budgets=rhythm_board.mixed_budget(scenes,budgets)
        elif len(scenes)>=2 and not scenes[-1].get('dialogue'):
            # Reopening after a successful penultimate card keeps its actual clock.
            prev=read(agent.s.run/'artifacts'/('shooting_scene_S'+str(len(scenes)-1)+'.json'))
            if prev and (prev.get('direction_digest') or not read(agent.s.run/'artifacts'/('shooting_scene_S'+str(len(scenes))+'.json'))):
                paired=rhythm_board.mixed_budget(scenes,budgets)
                if paired!=budgets and sum(round(24*x['seconds']) for x in prev['clips'])==paired[-2]:
                    budgets=paired
    return budgets,exchange_mode


def review_clock(agent,draft,direction=''):
    from . import readiness
    if not readiness.enabled(agent) or not agent.config.get('director_handoff') or direction:return draft
    if director_plan.source_scene_timing(agent.source):return draft
    scenes=draft.get('scenes')
    if not scenes or not agent.config.get('target_seconds'):return draft
    frames,exchange=board_clock(agent,scenes,agent.config['target_seconds'],{})
    if not exchange:return draft
    return {**draft,'scenes':[{**scene,'seconds':n/24} for scene,n in zip(scenes,frames,strict=True)]}


def build(agent,script,*,direction='',previous=None):
    cast=agent.config["generation_contract"]["cast"]
    check_script(script,cast)
    bible=library(agent,script,direction=direction,previous=previous)
    bible={**bible,'screen_names':character_names.resolve(cast,bible.get('screen_names'))}
    cast=character_names.named_cast(cast,bible['screen_names'])
    coverage_aliases = {alias: role for role, alias in bible['screen_names'].items() if alias not in cast}
    scenes=script["scenes"];target=agent.config["target_seconds"]
    locked=director_plan.source_scene_timing(agent.source)
    from . import rhythm_board, short_form
    budgets,exchange_mode=board_clock(agent,scenes,target,locked,direction=direction,previous=previous)
    output=[];assets={a["id"]:a for a in bible["assets"]};stage_ids={}
    for role,f in bible["character_reference_stages"].items():
        family=f.get("stages") if isinstance(f,dict) else f
        if not isinstance(family,list) or not family or not all(isinstance(x,dict) and nonempty(x.get("id")) for x in family):
            raise ValueError("Malformed character stage library for "+role)
        stage_ids[role]=[x["id"] for x in family]
    prompt="""Direct this entire scene in the full film. Return a JSON object with a clips array in playback order.
Follow the scene's point of view. Decide what the audience sees or hears at each turn, in what order,
and where a decision, discovery, or reaction becomes visible. Establish geography when it matters.
Design each scene as a sequence of playable setups: orient, build pressure, reveal the decisive
change, and give its consequence room to register wherever those functions are needed. Cut only
when the new setup reveals a new fact, redirects attention, or changes whose reaction matters.
Establish screen sides and a fixed landmark before a doorway, bridge, or other spatial crossing.
For wide or medium coverage, give the eye depth with one relevant near element, the action on
its own plane, and a readable location anchor behind it. For a tight reaction or insert, use
the precise face, hand or object and a simple background. Light and weather should support
visibility while keeping the film's medium and palette. Use a still camera when movement adds
nothing; otherwise choose one purposeful move with a visible start, object of attention and end.
Avoid repeated frontal two-shots. Use an insert for physical evidence and a reaction or reverse
only when it advances the beat. Never restage the same action after a cut.
Within render_spec, opening describes the initial positions and composition; camera describes
angle, size and any motivated move; action gives one ordered physical progression; closing gives
the observable consequence or reaction. Keep protected actions, actor, gaze, object owner and
state intact. Work in observable specifics, without film-quality adjectives or an extra schema.
The supplied registered_assets are the sole asset-ID authority for this stage. Match their descriptions and states.
Do not copy an unregistered ID from editor direction or previous shots. Those are creative intent, not asset declarations.
Use only a current registered ID with the appropriate purpose/state; do not silently substitute an incompatible state.
Each clip includes title, asset_ids (only required image IDs), visible_roles:[exact cast names], render_spec:{opening,action,camera,closing}
with four concise English visual directions, entry_state,exit_state.
Use frozen screen_names values only inside English visual prose. In visible_roles, camera_segments.visible_roles, offscreen_voice_only_roles and character_states use exact keys of cast, in their original language. No literal quotes, dialogue, reference labels or sound instructions inside render_spec.
Use line_ids:[1-based integers] to assign every given line ONCE, in order. No words are invented. Shot duration = max(action_s,spoken time)
if simultaneous, else sum, plus reaction_s. timing:{action_s:number,reaction_s:number,hold_s:number,speech_over_action:bool,cut_reason:string}.
Explain an observable cut trigger or the reason for holding in cut_reason. Preserve any scripted
on_screen_or_offscreen value. Choose framing that holds a visible speaker's unobstructed mouth
through the last syllable before cutting to a listener or detail. Use shot/reverse-shot when the
speaker or listener gains significance. Track screen direction, eyelines, distance, and prop
ownership through a continuous action. Motivate a spatial reset when you change the axis.
Make entry and exit states identify physical blocking and prop changes the next setup can match.
Use visible action and poses in entry/exit states, even for dialogue clips. Omit speech cues there.
hold_s is additional time the performance or object genuinely sustains. Plan sufficient coverage so total TARGET is between summed
minimum and supported holds. Use the provided 24fps scene frame budget. Choose clip boundaries and lengths
to serve the screenplay, using enough time for natural speech, physical action, and the reaction.
Separate elapsed milestones from additive durations. Each generated clip lasts 4 to 15 seconds.
A single set may have several camera angles. reference_views maps selected IDs to front/profile/back/face or wide/reverse/side/detail.
asset_requirements is an object keyed by specific image asset ID with present/absent/holding lists, empty_hands boolean, view/location optional.
Only request special state for a real story-critical difference. These are requirements for the individual reference image, not the whole shot.
Before adding each hard requirement, ask what the scene action or cut would miscommunicate if that detail were missing. Keep causal negatives, occupied or empty hands, and offscreen companions explicit. A face close-up need not show a wrist under the frame. Do not invent a stain, badge location or other decoration as a prerequisite for pressing a button or looking at someone. Preserve established wardrobe from visible takes.
Use only physical portrait angles for character references. Over-the-shoulder and shot/reverse-shot are film compositions: put them in render_spec, choose a rear or profile portrait for the foreground actor. The portrait establishes identity and clothing, not the set. Put a location requirement only on the set image. Neutral portraits, inserts and crop details need not show anything outside their frame. Keep the important prop in the performance,
not attached to every reference portrait. List offscreen_line_ids for off-screen occurrences. Use
offscreen_voice_only_roles for speakers entirely absent from the clip's images.
In a single mechanism shot with critical starting and ending states supply camera_contract {action_type:"single_mechanism",start_state,end_state,
visible_process,sound,start_asset_id,end_asset_id}; use English, leave optional asset IDs out if unavailable. Identity/eyelines for a group
take priority over endpoints; use action_type "identity_blocking". No new assets, no keyframe reference numbers.
Use a silent reaction or insert when it reveals something the current setup cannot deliver, and
preserve time to read it. Use the scene's performance to decide when to vary the pace."""
    multishot = clip_structure.enabled(agent.config)
    if multishot and agent.config.get("shooting_director"):
        prompt += "\nYou are the story director. Package each scene into playable generation clips with narrative point of view, causal action, consequence, entry and exit state and a motivated boundary. Decide where each clip begins and ends. Delegate internal setups and cuts to the shooting director. Omit camera_segments. Keep stimulus, perception and response within a narrative clip when playable. Register all genuinely visible participants. Leave lens, angle, blocking coverage, shot count and cut points to the shooting director. Provide render_spec as neutral physical staging and preserve endpoint contracts for continuous mechanisms. Treat one clearly linked stimulus, evidence and response as an editorial unit where they fit the generation time. Note when a clue first becomes readable and who can actually perceive it. Consecutive clips must advance the event, change a decision, or create a necessary pause."
    elif multishot:
        prompt = clip_structure.DIRECTOR_GUIDE + prompt + clip_structure.ENDPOINT_GUIDE
    from . import film_style
    style = film_style.for_agent(agent)
    if style:
        prompt += '\nUse the approved whole-film medium in every angle, including object inserts and reactions.'
    if direction:
        prompt += '\nProduction direction from the editor:\n' + direction
    handoff = agent.config.get('director_handoff')
    if handoff:
        from .continuity import GUIDE
        prompt += GUIDE
        prompt += '\nThe story director owns the physical scene. Each clip supplies director_beats:[{action,result}] in English, ordered by stimulus, response and consequence as appropriate. Keep each event once. Break a sustained action into meaningful changes of attention when appropriate. Together the beats cover the whole event. A single transformation may be one beat. Specify place, light, actor side, carried props and handoffs in opening and outcomes. Do not split an unchanged hold or camera move across clips. Reallocate spare time to observable causes and consequences. Include continuity_refs: registered image IDs needed to identify this location and any plot-critical prop. Use [] only for a genuinely independent detail. Scope location-image requirements to enduring geography, excluding movable actors and props. The shooting director chooses optics and cuts.'
        from .coverage_fix import PLAN
        from .director_handoff import STAGING_NOTE
        prompt += PLAN + STAGING_NOTE
    if handoff:
        prompt += (' A result is a visible change of pose, object state, gaze or position, or a specific audible cue. '
                   'Do not write about the audience knowing, seeing, understanding or feeling. Show the owner of '
                   'a decisive gesture if the screenplay calls for that person to perform it. Describe location, '
                   'surface and owner for offscreen cues too. Each clear scene reference anchors the setting. '
                   'Use short grounded physical verbs. For scene images use permanent features only. '
                   'In asset_requirements present, absent, holding are lists of things physically visible in that '
                   'individual image, e.g. {"present":["brass key"]}. Omit present if merely asking for the asset. '
                   'An existing source hold or silence has a cause and a visible performance, e.g. knuckles relaxing. '
                   ' Assign a separate director beat to each distinct physical stimulus, reply, and consequential '
                   'reaction. Write what the camera or microphone actually records. A reply from a different actor '
                   'is a new action; identify its owner, surface, count and location even when off screen. '
                   'Never hide the reply in the first action result. Declare visible participants when a reveal '
                   'depends on seeing them; preserve an expressly offscreen source. The detailed director chooses '
                   'how many of these beats to hold in one setup. If opening_deadline is supplied, budget time '
                   'from frame zero, ending the payoff clip no later than the deadline; mark it opening_payoff:true.')
    for index,(scene,frames) in enumerate(zip(scenes,budgets),1):
        sid=list(locked)[index-1] if locked else f"S{index}"
        source_scene = scene
        speech_partition = None
        if handoff:
            from .long_speech import partition
            candidate, source_ids = partition(scene, line_seconds, VIDEO_MAX_SECONDS - .35 - 1)
            if candidate is not scene:
                metadata = [
                    {"source_line_id": index, "line_ids": list(ids)}
                    for index, ids in enumerate(source_ids, 1)
                ]
                saved = read(agent.s.run / "artifacts" / ("shooting_scene_" + sid + ".json"))
                if saved is None or saved.get("speech_partition") == metadata:
                    scene, speech_partition = candidate, metadata

        grid=rhythm_board.exchange_grid(scene,frames) if exchange_mode and handoff and multishot and not speech_partition else []
        flexible_scene=bool(handoff and not locked and not previous and not direction and not grid)
        def valid(reply, *, incoming=False):
            if incoming and isinstance(reply.get("clips"),list):
                reply=adapt_input(reply,assets=assets)
                for row in reply["clips"]:
                    if isinstance(row,dict) and "exit_state" in row:
                        row["exit_state"]=physical_exit(row["exit_state"])
            raw=reply.get("clips")
            if not isinstance(raw,list) or not raw:
                raise ValueError("Missing clips.")
            from . import preparation, readiness
            if incoming and preparation.enabled(agent.config):
                preparation.normalize_board(agent,raw,scene,assets,sid)
            if incoming and grid:
                if not preparation.enabled(agent.config):
                    for row in raw:
                        if isinstance(row,dict):registered_prop_labels(row,assets)
                def review_field(value,lines,j):
                    return readiness.direction(agent,value,lines,f'{sid}:{j+1}')
                rhythm_board.expand(raw,grid,scene,frames,assets,bible["screen_names"],
                                    reviewer=review_field if readiness.enabled(agent) else None,
                                    local_repair=preparation.enabled(agent.config))
            if multishot or (incoming and coverage_aliases):
                raw = deepcopy(raw)
                for row in raw:
                    if not isinstance(row, dict):
                        raise ValueError("Each clip must be a director shot object.")
                    if multishot:
                        normalize_coverage_fields(row, cast, coverage_aliases if incoming else None)
                    elif incoming:
                        canonicalize_coverage_roles(row, coverage_aliases)
                    segments = row.get('camera_segments')
                    if (multishot and incoming and row.get('line_ids') and isinstance(segments, list) and len(segments) > 1
                            and not all(isinstance(segment, dict) and isinstance(segment.get('speech_lines'), list)
                                        for segment in segments)):
                        raise ValueError('Every camera segment in a dialogue clip needs explicit speech_lines; use [] for a silent setup.')
            if handoff and incoming:
                from .director_handoff import admit_image_shorthand, fit_reaction, named_image_requirements
                for row in raw:
                    # The cast registry owns canonical image IDs. A library may
                    # label the role with its name, rather than the type "character".
                    actors=dict(assets)
                    for owner,entry in cast.items():
                        if not isinstance(entry,dict):continue
                        ident=entry.get("image_asset_id")
                        image=assets.get(ident,{})
                        if (image.get('kind')=='image' and image.get('role') in
                                (owner,bible["screen_names"].get(owner),'character')
                                and image.get('character_role',owner)==owner):
                            actors[ident]=dict(image,role='character',name=owner)
                    named_image_requirements(row,actors,bible["screen_names"])
                    admit_image_shorthand(row)
                    admit_beats(row)
                    fit_reaction(row, scene)
            # The saved scene has already been allocated. Replay its own clock,
            # never a model-proposed budget or a new preference on a locked scene.
            rehearsal=frames
            pinned=None
            if handoff and not incoming and not locked:
                prior=[(x.get("production_timing") or {}).get("planned_frames") for x in raw]
                if all(type(n) is int and 96<=n<=VIDEO_MAX_FRAMES and
                       type(x.get("seconds")) in (int,float) and round(x["seconds"]*24)==n
                       for x,n in zip(raw,prior)):
                    rehearsal=sum(prior)
                    pinned=prior
            window=None
            if preparation.enabled(agent.config) and incoming and flexible_scene:
                window=preparation.scene_window(agent.config,output,budgets[index:])
            rows=timing(raw,scene,rehearsal,film_window=window,flex_frames=0 if locked else round(frames*.065),multishot=multishot,
                        fit_scene=bool(handoff and incoming and not locked and not previous),
                        brisk=bool(handoff and not locked and not previous and
                                   narrative.brisk(agent.source+' '+str(scene.get('action','')))))
            if window is not None:
                actual=sum(r['production_timing']['planned_frames'] for r in rows)
                if abs(actual-rehearsal)>round(frames*.065):
                    preparation.record(agent,'board',sid,'WARN','within_film_duration',
                                       proposed_frames=rehearsal,actual_frames=actual)
            if pinned is not None:
                for row,n in zip(rows,pinned):
                    tm=row['production_timing']
                    if not tm['minimum_frames']<=n<=tm['available_frames']:
                        raise ValueError('Retained clip clock conflicts with physical or spoken minimum.')
                    tm['planned_frames']=n
                    row['seconds']=n/24
            if handoff and index == 1:
                from .director_handoff import check_deadline, opening_deadline
                check_deadline(rows, opening_deadline(agent.source))
            for r in rows:
                if handoff:
                    from .director_handoff import prepare
                    prepare(r, assets)
                    for beat in r['director_beats']:
                        for field in ('action','result'):
                            beat[field] = physical_english(beat[field], cast)
                    prepare(r, assets)
                r["scene"]=sid;r["scene_id"]=sid
                if r.get("screen_names") is not None and r["screen_names"] != bible["screen_names"]:
                    raise ValueError("Scene screen_names must match the frozen film library.")
                r["screen_names"]=deepcopy(bible["screen_names"])
                spec=r.get("render_spec")
                if isinstance(spec,dict):
                    for field in ("opening","action","camera","closing","entry_state","exit_state"):
                        if field in spec:spec[field]=physical_english(spec[field],cast)
                    for field in ("entry_state","exit_state"):
                        if r.get(field):r[field]=physical_english(r[field],cast)
                        elif spec.get(field):r[field]=spec[field]
                who=r.get("visible_roles");ids=r.get("asset_ids",[])
                off=r.get("offscreen_voice_only_roles",[]);offs=r.get("offscreen_line_ids",[])
                if (incoming and isinstance(who,list) and isinstance(off,list) and isinstance(offs,list)
                        and all(isinstance(w,str) and w in cast for w in who+off)
                        and any(w in who for w in off)):
                    if readiness.enabled(agent):
                        # The actor can be visible while a voice-over comes from another
                        # time or location. Keep the actor. Attribute only the line(s).
                        for role in sorted(set(who).intersection(off)):
                            owned=[i for i,line in zip(r["line_ids"],r["dialogue"]) if line["speaker"]==role]
                            tagged=[i for i in owned if i in offs or
                                visibility(scene["dialogue"][i-1].get("on_screen_or_offscreen") or "on_screen")=="off_screen"]
                            if not tagged and len(owned)==1:
                                tagged=owned
                            if not tagged:
                                raise ValueError(f"{role} is visible. Use offscreen_line_ids for specific lines from {owned} instead of offscreen_voice_only_roles.")
                            offs=offs+[i for i in tagged if i not in offs]
                            off=[w for w in off if w!=role]
                            readiness.decide(agent,'board',warn='offscreen_by_line',subject=sid,detail=(role,tagged))
                if not isinstance(who,list) or any(w not in cast for w in who) or not isinstance(off,list) or any(w not in cast or w in who for w in off):
                    raise ValueError("Declare visible roles and offscreen-only roles using canonical names.")
                if not isinstance(offs,list) or any(i not in r["line_ids"] or (incoming and type(i) is not int)
                                                   for i in offs):
                    raise ValueError("Unknown offscreen line ID.")
                resolved_offscreen_ids = []
                resolved_voice_only = []
                for i,line in zip(r["line_ids"],r["dialogue"]):
                    speaker = line["speaker"]
                    requested_offscreen = speaker in off or i in offs
                    source = scene["dialogue"][i-1].get("on_screen_or_offscreen")
                    explicit = visibility(source) if incoming and source else None
                    if explicit == "on_screen" and requested_offscreen:
                        raise ValueError(f"Screenplay line {i} is on-screen and cannot be assigned off-screen.")
                    if requested_offscreen or explicit == "off_screen":
                        line["on_screen_or_offscreen"] = "off_screen"
                        if incoming:
                            resolved_offscreen_ids.append(i)
                            if speaker not in who and speaker not in resolved_voice_only:
                                resolved_voice_only.append(speaker)
                            continue
                    if speaker not in who and speaker not in off:
                        raise ValueError("A speaking role must be visible or explicitly offscreen-only.")
                if incoming:
                    if resolved_offscreen_ids:
                        r["offscreen_line_ids"] = resolved_offscreen_ids
                        r["offscreen_voice_only_roles"] = resolved_voice_only
                    else:
                        r.pop("offscreen_line_ids",None)
                        r.pop("offscreen_voice_only_roles",None)
                if not isinstance(ids,list):
                    raise ValueError('asset_ids must be a list. ' + registered_id_problem([],assets))
                unknown = [i for i in ids if not isinstance(i,str) or i not in assets]
                if unknown:
                    raise ValueError(registered_id_problem(unknown,assets))
                admit_states(r,stage_ids)
                if incoming and readiness.enabled(agent):readiness.normalize_stages(agent,r,bible["character_reference_stages"],sid)
                if handoff:
                    from .continuity import admit_actors
                    from .production_assets import requirements as screen_rules
                    admit_actors(r,stage_ids,cast,screen_rules(r)[1])
                for w in who:
                    if cast[w]["image_asset_id"] not in ids:ids.append(cast[w]["image_asset_id"])
                camera=r.get('camera_contract') or {}
                if not isinstance(camera,dict):
                    raise ValueError('camera_contract must be an object with registered image endpoint IDs.')
                for field in ('start_asset_id','end_asset_id'):
                    ident=camera.get(field)
                    if ident is not None and ident != '':
                        if not isinstance(ident,str) or ident not in assets or assets[ident].get('kind')!='image':
                            raise ValueError(registered_id_problem([ident], [k for k,a in assets.items() if a.get('kind')=='image'],kind='image endpoint'))
                        if ident not in ids: ids.append(ident)
                r["asset_ids"]=ids
                from .production_assets import requirements
                rules,blocked,_=requirements(r)
                if any(i not in assets or assets[i]["kind"]!="image" for i in set(rules)|blocked):
                    raise ValueError(registered_id_problem(
                        sorted(i for i in set(rules)|blocked if i not in assets or assets[i].get('kind')!='image'),
                        [k for k,a in assets.items() if a.get('kind')=='image'],kind='visual requirement'))
                if set(rules)-set(ids):raise ValueError("Required image must be in asset_ids.")
                if any(len(stage_ids[w])>1 for w in who) and not r.get("character_states"):
                    raise ValueError("Explicit stage required when a visible character changes appearance.")
                r.setdefault("character_states",{w:{"stage":stage_ids[w][0]} for w in who})
                if multishot:
                    raw_segments = r.get('camera_segments')
                    if isinstance(raw_segments, list):
                        raw_segments = [{
                            **segment, **{k: physical_english(segment.get(k), cast) for k in clip_structure.FIELDS}}
                            if isinstance(segment, dict) else segment for segment in raw_segments]
                    segments = clip_structure.normalize(raw_segments, r, cast=cast, allow_single=True)
                    if len(segments) > 1:
                        if (r.get('camera_contract') or {}).get('action_type') in ('single_mechanism', 'endpoint_staging'):
                            raise ValueError('FL2VA requires a continuous single shot, without camera_segments.')
                        r['camera_segments'] = segments
                        r['render_spec'] = clip_structure.source_direction(segments)
                    else:
                        if segments:
                            # The director supplied one setup explicitly. Keep its
                            # staging, parent endpoints and normal single-shot route.
                            r['render_spec'] = {**(spec or {}), **{
                                k: segments[0][k] for k in clip_structure.FIELDS}}
                        r.pop('camera_segments', None)
                        suggestion = production_camera.qualify_contract(r)
                        if suggestion is not None:
                            r['camera_contract'] = suggestion
                direction = r.get('render_spec')
                if (not r.get('camera_segments') and isinstance(direction, dict)
                        and isinstance(direction.get('camera'), str) and r.get('dialogue')):
                    speakers = {line['speaker'] for line in r['dialogue']
                                if visibility(line.get('on_screen_or_offscreen') or 'on_screen') == 'on_screen'}
                    direction['camera'] = clip_structure.speaker_framing(direction['camera'], speakers)
                r["action"]=r["render_spec"]["action"] if isinstance(r.get("render_spec"),dict) and "action" in r["render_spec"] else ""
            director_plan.validate({**bible,"clips":rows},agent.config,source_scene_ids=locked)
            admitted = {**reply, "clips": rows}
            if speech_partition:
                admitted["speech_partition"] = speech_partition
            return admitted
        inputs={"source":agent.source,"selected_screenplay":script,"scene":scene,"scene_id":sid,
            "script_lines":dict(enumerate(scene["dialogue"],1)),"target_seconds":frames/24,
            "scene_frame_budget":{"fps":24,"target_frames":frames,"minimum_clip_frames":96,
                                  "maximum_clip_frames":VIDEO_MAX_FRAMES},
            "prior_exit":output[-1].get("exit_state") if output else None,
            "previous_scene_change":(scenes[index-2].get("change") or scenes[index-2].get("action")) if index > 1 else None,
            "next_scene_purpose":scenes[index].get("purpose") if index < len(scenes) else None,
            "recent_coverage":[{"camera":row["render_spec"]["camera"],"exit_state":row.get("exit_state")}
                               for row in output[-2:]],
            **({"film_visual_style":style} if style else {}),
            "asset_ids_and_purposes":[[k,a.get("name"),a.get("role")] for k,a in assets.items()],
            "registered_assets":asset_hints(bible),"asset_id_authority":"current frozen shooting_library", "cast":cast, "screen_names":bible["screen_names"],
            "stage_ids":stage_ids}
        scene_prompt = prompt
        if handoff:
            from . import narrative
            inputs['audience_bridge'] = narrative.bridge(scenes[index-2] if index>1 else None,scene)
            from . import sound_stage
            if not locked and not previous and short_form.active(agent.source,agent.config):
                scene_prompt+=short_form.BOARD
                if scene.get('dialogue'):
                    inputs['assess_short_exchange']=True
            scene_prompt += sound_stage.BOARD
            if sound_stage.mode(agent.config):
                scene_prompt += sound_stage.SCORE
            scene_prompt += narrative.BOARD
            inputs['speech_frames_by_line']={i:math.ceil(24*line_seconds(word))
                                             for i,word in enumerate(scene["dialogue"],1)}
            scene_prompt += (" At 24 fps count the supplied speech frames, 0.18s between lines, "
                             "and a 0.35s speech margin. Add action time unless speech literally overlaps it, "
                             "then use the longer of those two. Reserve reaction time separately. "
                             "Keep the sum within each clip and the scene budget; do not pad every clip. "
                             "Each director_beats item is ONE object containing BOTH action and result.")
            scene_prompt += ('\nFor a confrontation already underway, start on the triggering action. '
                             'Do not prepend a static empty view that reveals a supposedly hidden seat. '
                             'If a character is waiting, establish the room through a restricted view, '
                             'then reveal that person in the same position. Bind every person who enters '
                             'frame even briefly. In visual prose use English screen_names and English '
                             'object descriptions; reserve original names for role fields and lines. End exit_state on a visible physical fact, with no editorial transition or theme. State gaze and grip changes only in director_beats, never as custom asset fields. Use English for every prop in staging. Use curly quotes inside Chinese string values.')
        if speech_partition:
            inputs["speech_partition"] = speech_partition
            inputs["original_scene_dialogue"] = source_scene["dialogue"]
            scene_prompt += (
                "\nThe scene dialogue and script_lines contain timed fragments of long speeches. "
                "Assign these new line IDs in order exactly once. Speech from one original line "
                "continues at a natural pause; stage each fragment separately if needed to fit the "
                "clip and keep dialogue, delivery, and visibility unchanged. Do not assign the "
                "original IDs or duplicate a fragment."
            )
        if handoff and index == 1:
            from .director_handoff import opening_deadline
            inputs['opening_deadline'] = opening_deadline(agent.source)
            if not locked and not previous and not inputs['opening_deadline'] and scene.get('dialogue') and short_form.active(agent.source,agent.config):
                inputs['prefer_immediate_exchange']=True
        if previous:
            inputs['previous_shots_for_revision'] = revision_shots(previous,sid,set(assets),stage_ids)
        if grid:
            inputs['rehearsal_cards']=grid
            if index==1 and inputs.get('prefer_immediate_exchange') and len(grid[0]['line_ids'])>1:
                inputs['opening_exchange_line_ids']=grid[0]['line_ids']
            if scene.get('blocking_detail'):
                scene_prompt_note=' Treat blocking_detail as optional concurrent staging, never a replacement, extra time, or an action to perform twice. The scene action, original event order, final instant and locked lines take precedence.'
            else:
                scene_prompt_note=''
            scene_prompt=(rhythm_board.BRIEF+short_form.BOARD+sound_stage.BOARD+
                          (sound_stage.SCORE if sound_stage.mode(agent.config) else '')+narrative.BOARD)
            scene_prompt+=' Keep any sounds outside English visual fields. Each spoken exchange belongs entirely in line_ids. Only depict facts visible through a camera.'
            if inputs.get('opening_exchange_line_ids'):
                scene_prompt+=' Stage opening_exchange_line_ids as one exchange in the first card. Put the response on camera instead of holding on a pose after one short line.'
            scene_prompt+=scene_prompt_note
            scene_prompt+=' Bind each on-screen speaker in visible_roles. Include the set in asset_ids. Use short concrete physical cut reasons. Return valid JSON only.'
        if handoff:
            from .pace_policy import BLOCK
            scene_prompt += BLOCK
        if any(len(v)>1 for v in stage_ids.values()):
            scene_prompt+='\nFor every visible multi-stage role in EVERY card include character_states: {"<cast key>":{"stage":"<exact id from stage_ids>"}}. Stage is an ID, never an asset filename.'
        from . import readiness
        if readiness.enabled(agent):
            scene_prompt+=readiness.COVERAGE
            inputs['stage_modes']=agent.config.get('character_reference_policy',{}).get('role_transition_modes',{})
            inputs['prior_stage_bindings']={role:next((c['character_states'][role] for c in reversed(output)
                if role in (c.get('character_states') or {})),None) for role in stage_ids}
        def shoot(suffix=""):
            return readiness.scene(agent,"director/scene_"+sid+suffix,scene_prompt,inputs,
                validate=lambda reply:valid(reply,incoming=True))
        if handoff and not previous and not direction and agent.config.get('studio_sound_design'):
            raw=scene_checkpoint(agent,sid,scene_prompt,inputs,shoot)
        else:
            raw=agent.artifact("shooting_scene_"+sid,shoot)
        # New replies are admitted once. Retained scene artifacts already own their
        # coverage and keep the earlier replay rules, including the original durations.
        try:validated = valid(raw)["clips"]
        except ValueError as exc:
            readiness.decide(agent,'board',block='structure',subject=sid,detail=exc)
            raise
        readiness.decide(agent,'board',subject=sid)
        if handoff:
            from . import continuity_editor
            from . import preparation
            try:
                validated = continuity_editor.revise(agent,scene,validated,assets,bible['screen_names'],sid,valid,
                    boundary={'transition':inputs['audience_bridge'],'planned_previous_exit':inputs['prior_exit']})
            except preparation.InvalidReply:
                if not preparation.enabled(agent.config):
                    raise
                # Keep the admitted scene when the optional editor itself returns malformed JSON.
                preparation.record(agent,'board',sid,'WARN','continuity_reply_invalid',action='keep_verified_scene')
        if multishot and not handoff:
            cap = (agent.config.get('production_contract') or {}).get('max_action_beats', 3)
            validated = clip_structure.group_adjacent(validated, permit_inferred=True,
                                                     max_action_beats=cap, asset_specs=assets)
        if grid:
            # Estimate only. The actual debit must pass the complete native-duration
            # budget when the clip director chooses a separate setup.
            for c in validated:
                if not any(c.get(k) for k in ('camera_contract','completion_split','camera_segments','dialogue_timeline')):
                    c['production_timing']['camera_reserve_frames']=min(48,360-round(c['seconds']*24))
        output.extend(validated)
        if grid and index==len(scenes) and scene.get('post_action'):
            output=rhythm_board.price_final_action(output,agent.config)
    if handoff:
        from . import sound_stage
        sound_stage.assign(output,agent.config)
    return director_plan.validate({**bible,"title":script.get("title"),"clips":output},agent.config,source_scene_ids=locked)
