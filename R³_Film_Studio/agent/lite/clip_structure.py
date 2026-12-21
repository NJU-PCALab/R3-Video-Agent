"""Storyboard coverage inside a single generation, independent of literal speech."""
from copy import deepcopy
import math
import re

from .storage import VIDEO_MAX_FRAMES

FIELDS = ('opening', 'action', 'camera', 'closing')
MIN_FRAMES = 30
REFERENCE_LIMIT = 5

DIRECTOR_GUIDE = """
Block the scene from a clear point of view before packaging generation clips.
Track what the audience knows, what a character notices or decides, and which
visible action or reaction changes that understanding. Establish geography
when the story needs it. Hold the setup through a revealing change in a face
or through a readable action. A continuous move can reveal information too.
Use an insert for evidence that would otherwise be missed, or a reverse for a
reaction that changes the meaning of the exchange. Avoid a fixed cut rate.
For dialogue coverage keep compatible eyelines and screen direction. For an
action cut preserve the direction, motion phase and prop ownership; show the
change once. If an axis change is intentional, visibly reorient the viewer.

After choosing coverage, combine two or three genuinely different setups
of one event only when they share continuous time and compatible references,
and the performances fit within fifteen seconds. A short line and a silent
reaction are viable. Plan separate generation clips for difficult exchanges
or conflicting asset states. A verified first/last-frame setup stays single.
For each internal cut give cut_on (the physical moment motivating the cut)
and reveal (what becomes readable immediately afterward), in English.

Each camera_segments entry has {weight,visible_roles,opening,action,camera,closing}.
Weights are relative screen time. Each segment lasts at least 1.25 seconds.
Give the parent render_spec the first opening, last closing and all actions in
order. In every dialogue clip with multiple setups, add speech_lines to EVERY
segment. These are 1-based positions within THIS clip's
line_ids list, not within the scene. Each literal line belongs entirely to one
segment, in source order. For on-screen speech the mouth must be unobstructed
and facing a readable angle during the full line. Hands, props, backs of heads
and listener-only inserts get [] unless the scripted voice is explicitly off
screen. A speaker can be visible in the scene and still be out of that setup.
Keep an insert after the line, or put both the mouth and hand action in the
same composition if both are needed at once. Use [] for a
silent reaction, and reserve room for the actual line. Never switch speakers
or cut a line in half to fit. Example: a clip with scene line_ids [7] may use
speech_lines [1] in the speaker's setup and [] in a silent listener reaction.
Omit camera_segments for a single setup. In the action field describe what the
viewer sees (e.g. fingers tighten on the cart handle). Put the spoken words in
the screenplay and assign their IDs; the audio renderer uses those exact lines.

For an exchange, use two or three setups when the answer, an insert or a
reaction reveals something to the audience. You may also mark two adjacent
rows of one event with the same generation_group. They must share a set and
compatible references and fit fifteen seconds together. Finish each whole
spoken line in its assigned setup. Keep any matching
first-frame/last-frame setup separate. Use the actual event, spatial relationship and exposure budget
to decide which cuts belong, and never manufacture an extra event for variety.
"""

ENDPOINT_GUIDE = """
For each silent single shot choose camera_contract or explain why it is
unanchored. A scripted physical object transition, fixed-layout document or
same-axis continuation can use action_type 'endpoint_staging' with
endpoint_mode 'first' or 'first_last'. Give concrete English start_state,
end_state, visible_process and sound. Use start_source:'previous' only to
continue the prior accepted final state from the same angle in the same room.
Optional start_asset_id and end_asset_id must name registered images.
A declared image is a full cinematic frame, not a character turnaround.
Only use start_text/end_text for literal text already approved in on_screen_text.
For silent role actions, important cast identity, eyelines or blocking keep
Ref2VA. A clip with two or more visual segments cannot be endpoint-anchored.
"""


def enabled(config):
    return (config.get('industrial_production') or {}).get('multishot') is True


def performance_budget(clip, catalog):
    """Pin per-line estimates for this execution only, after deferred voices exist.
    Reserve at least the normal planning estimate plus acting room, even for a fast voice."""
    from .content import speech_budget
    return speech_budget(clip,catalog)['utterances']


def speech_layout(value, lines, *, allow_single=False, performance=None):
    """Reserve per-cut speech at the normal host's conservative supported rate."""
    if not isinstance(value, list) or not any(isinstance(c, dict) and 'speech_lines' in c for c in value):
        return None
    from .content import speech_units

    if len(value) < (1 if allow_single else 2):
        raise ValueError('Per-cut dialogue requires two or three segments and literal source lines')
    assignments = [c.get('speech_lines') if isinstance(c, dict) else None for c in value]
    if not lines and all(isinstance(c, dict) and
                         ('speech_lines' not in c or c['speech_lines'] == []) for c in value):
        return None
    if (any(not isinstance(seq, list) or any(type(i) is not int for i in seq) for seq in assignments)
            or [i for seq in assignments for i in seq] != list(range(1,len(lines)+1))):
        raise ValueError('Assign each clip speech line exactly once in source order')
    estimates = []
    if performance is not None and (not isinstance(performance,list) or len(performance)!=len(lines)):
        raise ValueError('Incomplete director speech clock')
    for idx,line in enumerate(lines):
        unit, size = speech_units(line['text'])
        seconds=round(size / (1.5 if unit == 'words' else 2.5), 2)
        if performance is not None:
            ref=performance[idx]
            if not isinstance(ref,dict) or any(ref.get(k)!=line.get(k) for k in ('speaker','text')):
                raise ValueError('Director speech clock is stale')
            estimate=ref.get('estimated_speech_seconds')
            if type(estimate) not in (int,float) or not math.isfinite(estimate) or estimate<=0:
                raise ValueError('Invalid director speech estimate')
            seconds=estimate if ref.get("basis")=="verified_active_speech_vad" else max(estimate,round(size/(2.2 if unit=="words" else 4.0),2))
        estimates.append(seconds)
    result = []
    for seq in assignments:
        # A .2s lead and .6s tail retain the original whole-clip speech margins
        # even when a line is followed by a cut to a silent reaction.
        frames = math.ceil(24 * (.8 + sum(estimates[i-1] for i in seq) + .12 * (len(seq)-1))) if seq else 0
        result.append((list(seq), max(frames, MIN_FRAMES)))
    return result


def _speaking_action_owner(action, cast):
    """Identify a redundant, attributed speech cue without treating its gloss as film direction."""
    cue = re.fullmatch(
        r'(?:the )?([a-z][a-z -]*?) speaks(?: thanks| (?:requesting|asking for) '
        r'(?:(?:a|an|the) )?(?:(?:small|large|little|big) )?[a-z][a-z-]*'
        r'| dismissing (?:the )?[a-z][a-z-]*)?\.?', action.strip(), re.I)
    if not cue:
        return None
    subject = cue[1].casefold()
    matches = []
    for role, spec in cast.items():
        aliases = {role.casefold(), (spec.get('screen_name') or '').casefold().removeprefix('the ')}
        # A compact English role, e.g. "vendor" in "A Chinese pear vendor in his thirties".
        head = re.match(r'(?:an? |the )([a-z -]+?)(?=\s+(?:in|with|wearing|dressed|holding|who)\b|[,.]|$)',
                        spec.get('description') or '', re.I)
        if head:
            words = head[1].casefold().split()
            if words:
                aliases.add(words[-1])
        if subject in aliases:
            matches.append(role)
    return matches[0] if len(matches) == 1 else None


_OBSTRUCTED_SPEECH_CAMERA = re.compile(
    r'\b(?:close[ -]*up|insert(?: shot)?|macro)(?:\s+(?:of|on|at|showing|framing|the|a|his|her|their))*'
    r'\s+(?:hands?\b|hand[ -]?off\b|fingers?\b|feet\b|(?:a |the )?(?:prop|object|document)\b)'
    r'|\b(?:hands?|fingers?|eyes|feet)\s+only\b|\b(?:back of (?:the |his |her |their )?head)\b'
    r'|\b(?:mouth|face)\s+(?:is\s+)?(?:hidden|obscured|out of frame|off[ -]screen)\b',
    re.I,
)


def speaker_framing(camera, speakers, *, reverse=False):
    """Retain hand action while making an assigned visible line physically filmable."""
    if not speakers or not _OBSTRUCTED_SPEECH_CAMERA.search(camera):
        return camera
    if len(speakers) > 1:
        return ('Medium two-shot with the speaking faces readable and unobstructed, '
                'including the specified action in the lower frame.')
    return ('Reverse medium close-up' if reverse else 'Medium close-up') + (
        ' on the assigned speaker, with the mouth unobstructed and the specified '
        'hand or prop action visible in the lower frame.')


def normalize(value, clip, *, cast=None, allow_single=False):
    """Validate geometry and preserve roles and durations independently of prompts."""
    if value is None or value == []:
        return []
    if not isinstance(value, list) or not (1 if allow_single else 2) <= len(value) <= round(clip['seconds'] * 24) // MIN_FRAMES:
        raise ValueError('Too few setups or insufficient clip duration for the requested coverage')
    from .binding_contract import english_direction
    from .binding_timeline import visibility
    from .dialogue_integrity import visual_only
    from .evidence_policy import normal

    recorded_roles = set(clip.get('visible_roles') or [])
    lines = clip.get('dialogue', [])
    layout = speech_layout(value, lines, allow_single=allow_single,performance=clip.get("_performance_budget"))
    def visible(row):
        return visibility(row.get('on_screen_or_offscreen') or 'on_screen') == 'on_screen'

    on_screen = {row['speaker'] for row in lines if visible(row)}
    cuts = []
    for position, shot in enumerate(value):
        if not isinstance(shot, dict):
            raise ValueError('Each camera segment needs its own physical direction')
        weight, who = shot.get('weight'), shot.get('visible_roles')
        if type(weight) not in (int, float) or not math.isfinite(weight) or not .1 <= weight <= 1000:
            raise ValueError('Each camera segment must specify a positive relative weight')
        if (not isinstance(who, list) or any(not isinstance(role, str) for role in who)
                or len(set(who)) != len(who) or (layout is None and not on_screen.issubset(who))
                or not set(who).issubset(recorded_roles)):
            raise ValueError('A camera segment changed its registered roles or hid an on-screen speaker')
        if layout is not None:
            assigned, minimum = layout[position]
            for index in assigned:
                line = lines[index-1]
                if visible(line) != (line['speaker'] in who):
                    raise ValueError('A camera segment disagrees with its assigned line\'s source speaker visibility')
        direction = {}
        for field in FIELDS:
            raw = shot.get(field)
            if not isinstance(raw, str) or re.search(r'\[\s*shot\b', raw, re.I):
                raise ValueError('A camera segment needs physical directions, without shot labels')
            clean = english_direction(raw)
            if not clean:
                raise ValueError('Camera segment direction is empty')
            direction[field] = clean
        if lines and clip.get('director_beats'):
            from .dialogue_integrity import photograph_only
            for k in ('opening','action','closing'):
                if not any(normal(line['text']) in normal(direction[k]) for line in lines):
                    direction[k]=photograph_only(direction[k])
        raw_action = direction['action']
        if layout is not None and assigned and all(visible(lines[i-1]) for i in assigned):
            # The cut owns these lines already. Remove only a bare trailing
            # delivery annotation, leaving the authored visible action intact.
            direction['action'] = re.sub(
                r'\s+while speaking (?:his|her|their|the) (?:assigned )?(?:line|lines)\.?$',
                '', raw_action, flags=re.IGNORECASE)
        direction, audit = visual_only(direction, silent=not clip.get('dialogue'))
        if (audit['fallback_fields'] == ['action'] and layout is not None and len(assigned) == 1
                and visible(lines[assigned[0]-1]) and not audit['trimmed_units']
                and len(audit['removed_units']) == 1
                and audit['removed_units'][0]['reasons'] == ['speech_paraphrase_or_verbal_direction']
                and not any(normal(line['text']) in normal(raw_action) for line in lines)):
            actor_names = cast if cast is not None else {role: {} for role in recorded_roles}
            if _speaking_action_owner(raw_action, actor_names) == lines[assigned[0]-1]['speaker']:
                # This setup already owns the literal line. Reuse its authored physical
                # outcome rather than sending a second, paraphrased line or inventing acting.
                direction['action'] = direction['closing']
                audit['fallback_fields'] = []
        if audit['fallback_fields'] or any(normal(line['text']) in normal(value)
                for line in clip.get('dialogue', []) for value in direction.values()):
            raise ValueError('Provide physical camera directions without spoken lines or a competing timeline')
        speaking = {lines[i-1]['speaker'] for i in assigned if visible(lines[i-1])} if layout is not None else on_screen
        camera = speaker_framing(direction['camera'], speaking)
        if camera != direction['camera'] and cuts and cuts[-1]['camera'] == camera:
            camera = speaker_framing(direction['camera'], speaking, reverse=True)
        direction['camera'] = camera
        if cuts and cuts[-1]['camera'].casefold() == direction['camera'].casefold():
            # Matched singles of two different actors are an intentional cross-cut.
            # Retain both subjects, reveal and outgoing action through revalidation.
            prev=cuts[-1]['visible_roles']
            if not (clip.get('director_beats') and len(who)==len(prev)==1 and who!=prev
                    and all(isinstance(shot.get(k),str) and 0<len(shot[k].strip())<=350
                            for k in ('cut_on','reveal'))
                    and direction['action'].casefold()!=cuts[-1]['action'].casefold()):
                raise ValueError('A cut needs a different camera composition')
        cut = {'weight': weight, 'visible_roles': list(who), **direction}
        if position:
            for field in ('cut_on', 'reveal'):
                note = shot.get(field)
                if isinstance(note, str) and 0 < len(note.strip()) <= 350:
                    cut[field] = note.strip()
        if layout is not None:
            cut.update(speech_lines=assigned, minimum_frames=minimum)
        cuts.append(cut)
    if set().union(*(set(c['visible_roles']) for c in cuts)) != recorded_roles:
        raise ValueError('No registered visible role may disappear from all camera segments')
    frame_ranges(cuts, clip['seconds'])
    return cuts


def frame_ranges(cuts, seconds):
    """Fit exact 24fps boundaries without drifting when an admitted tail grows."""
    total = round(seconds * 24)
    remaining = total - sum(s.get('minimum_frames', MIN_FRAMES) for s in cuts)
    if remaining < 0:
        raise ValueError('Clip is too short for its internal cuts')
    weight = sum(s['weight'] for s in cuts)
    before = 0
    start = 0
    result = []
    required = 0
    for shot in cuts:
        before += shot['weight']
        required += shot.get('minimum_frames', MIN_FRAMES)
        end = required + round(remaining * before / weight)
        result.append((start, end))
        start = end
    return result


def speech_timeline(clip, estimates):
    """Build literal windows entirely within the source-owned camera segments."""
    raw = clip.get('camera_segments') or []
    if not raw or not any('speech_lines' in shot for shot in raw):
        return None
    cuts = normalize(raw, clip)
    result = []
    lines = clip['dialogue']
    authority = clip.get('dialogue_timeline') or []
    if authority:
        from .binding_timeline import visibility
        if len(authority) != len(lines):
            raise ValueError('Source speech windows must cover every declared camera line')
        for line, row in zip(lines, authority):
            if row.get('speaker') != line['speaker'] or row.get('text',line['text']) != line['text']:
                raise ValueError('Source speech window changes its speaker or literal words')
            result.append({**row, 'text':line['text'],
                           'on_screen_or_offscreen':line.get('on_screen_or_offscreen') or 'on_screen'})
        check_speech_windows(clip, cuts, [
            {**row, 'script_index':index, 'visibility':visibility(row['on_screen_or_offscreen'])}
            for index, row in enumerate(result)])
        return result
    if len(lines) != len(estimates):
        raise ValueError('Speech estimates must cover every source occurrence')
    for segment, (first, last) in zip(cuts, frame_ranges(cuts, clip['seconds'])):
        cursor = first/24 + .2
        for index in segment['speech_lines']:
            line = lines[index-1]
            end = cursor + estimates[index-1]['estimated_speech_seconds']
            if end > last/24 - .5 + 1e-6:
                raise ValueError('A literal line exceeds its camera segment at the supported speech rate')
            result.append({'speaker': line['speaker'], 'text': line['text'], 'start_s': round(cursor, 6),
                           'end_s': round(end, 6), 'on_screen_or_offscreen': line.get('on_screen_or_offscreen') or 'on_screen'})
            cursor = end + .12
    return result


def check_speech_windows(clip, cuts, bindings):
    """Prove each compiled line uses its recorded window and source visibility."""
    if not cuts or not any('speech_lines' in shot for shot in cuts):
        return
    from .binding_timeline import visibility

    if len(bindings) != len(clip.get('dialogue', [])):
        raise ValueError('A cut plan does not account for every literal speech binding')
    for segment, (first, last) in zip(cuts, frame_ranges(cuts, clip['seconds'])):
        for index in segment['speech_lines']:
            line = clip['dialogue'][index-1]
            row = bindings[index-1]
            expected = visibility(line.get('on_screen_or_offscreen') or 'on_screen')
            subdivisions = row.get('visibility_segments') or [row]
            finite_times = all(type(row.get(k)) in (int,float) and math.isfinite(row[k]) for k in ('start_s','end_s'))
            if (row.get('speaker') != line['speaker'] or row.get('script_index') != index-1 or not finite_times
                    or not first/24 <= row['start_s'] < row['end_s'] <= last/24 - .5 + 1e-6
                    or any(span.get('visibility') != expected for span in subdivisions)):
                raise ValueError('Literal speech moved outside its source camera segment or changed visibility')


def marker(index, frame):
    if index == 1:
        return '[Shot 1] '
    return f'[Shot {index}] At 00:{frame / 24:06.3f}, cut to the following composition. '


def source_direction(cuts):
    """The parent carries cause and endpoints for the unchanged R3 event ledger."""
    return {'opening': cuts[0]['opening'], 'closing': cuts[-1]['closing'],
            'action': ' Then '.join(s['action'].rstrip('.') + '.' for s in cuts),
            'camera': ' Cut to '.join(s['camera'].rstrip('.') + '.' for s in cuts)}


def local_amendment(clip, value):
    """Revise framing without changing the shot's event, cast or cut count."""
    source = clip.get('camera_segments') or []
    if not source or not isinstance(value, list) or len(value) != len(source):
        return source
    amended = deepcopy(source)
    for row, prior in zip(value, amended):
        if not isinstance(row, dict) or set(row) - {'camera'} or not isinstance(row.get('camera'), str):
            return source
        prior['camera'] = row['camera']
    try:
        return normalize(amended, clip)
    except ValueError:
        return source


def global_amendment(clip, value, seconds):
    prior = clip.get('camera_segments') or []
    actual = normalize(value, {**clip, 'seconds': seconds})
    if not prior or len(actual) != len(prior) or any(
            any(a.get(k) != b.get(k) for k in ('weight', 'visible_roles', 'speech_lines')) for a, b in zip(actual, prior)):
        raise ValueError('Physical coverage changes must preserve the number, cast and weighting of the cuts')
    for index, cut in enumerate(actual[1:], 1):
        if actual[index-1]['closing'] == prior[index-1]['closing'] and all(
                cut[field] == prior[index][field] for field in ('opening', 'action', 'closing')):
            for field in ('cut_on', 'reveal'):
                if field in prior[index]:
                    cut.setdefault(field, prior[index][field])
    return actual


def review_findings(visual, shot_targets):
    """Separate intended cuts from independently observed cuts in the sampled take."""
    if not shot_targets:
        return []
    raw = visual.get('cut_observation')
    expected = [row['start_frame']/24 for row in shot_targets[1:]]
    if isinstance(raw, dict) and raw.get('status') == 'observed':
        cuts, summary = raw.get('cuts'), raw.get('summary')
        if (isinstance(summary, str) and summary.strip() and isinstance(cuts, list)
                and all(isinstance(c, dict) and type(c.get('time_s')) in (int,float)
                        and 0 < c['time_s'] < shot_targets[-1]['end_frame']/24
                        and isinstance(c.get('observation'),str) and c['observation'].strip() for c in cuts)):
            times = [c['time_s'] for c in cuts]
            if times == sorted(set(times)):
                if len(times) == len(expected) and all(abs(a-b) <= .8 for a,b in zip(expected,times)):
                    return []
                evidence = ('Observed hard cuts at ' + str(times) + ' seconds, planned at ' + str(expected)
                            + ' seconds. ' + summary[:1200])
                return [_cut_finding(evidence, 'major', 'observed_content_defect')]
    return [_cut_finding('Sampled video has no grounded assessment of the requested internal cuts.',
                         'uncertain', 'review_uncertain')]


def _cut_finding(evidence, severity, kind):
    return {'id': 'visual:check:internal_cuts', 'role': 'visual', 'category': 'internal_cuts',
            'severity': severity, 'kind': kind, 'state': 'open', 'observation': evidence}


def sampled_cut_review(raw, shot_targets, sampled_frames, fps):
    """Constrain a visual observation to actual adjacent samples from this take."""
    result = {'status': 'unknown', 'cuts': [],
              'summary': 'The submitted visual samples did not establish the observed cut boundaries.'}
    uncertain = [_cut_finding(result['summary'], 'uncertain', 'review_uncertain')] if shot_targets else []
    if (not isinstance(raw, dict) or raw.get('status') != 'observed'
            or not isinstance(raw.get('summary'), str) or not raw['summary'].strip()
            or not isinstance(raw.get('cuts'), list) or len(sampled_frames) < 2):
        return result, uncertain
    next_sample = dict(zip(sampled_frames, sampled_frames[1:]))
    marks = []
    last = -1
    for item in raw['cuts']:
        if not isinstance(item, dict):
            return result, uncertain
        before, after = item.get('before_frame'), item.get('after_frame')
        old, new = item.get('before_view'), item.get('after_view')
        if (type(before) is not int or type(after) is not int or before < last
                or next_sample.get(before) != after
                or not all(isinstance(view, str) and view.strip() for view in (old, new))
                or old.strip().casefold() == new.strip().casefold()):
            return result, uncertain
        last = after
        first_s, last_s = before/fps, after/fps
        mark = {'before_frame': before, 'after_frame': after,
                'time_s': (first_s + last_s)/2, 'time_range_s': [first_s, last_s],
                'observation': f'{old.strip()[:420]} → {new.strip()[:420]}'}
        for field in ('coverage', 'continuity'):
            verdict = item.get(field)
            mark[field] = verdict if verdict in ('match', 'mismatch') else 'unknown'
        marks.append(mark)
    result.update(status='observed', cuts=marks, summary=raw['summary'].strip()[:1200],
                  sample_end_s=(sampled_frames[-1]+1)/fps)
    expected = [row['start_frame']/24 for row in shot_targets[1:]]
    if len(expected) != len(marks):
        observation = f'Found {len(marks)} hard cuts; requested {len(expected)}. ' + result['summary']
        return result, [_cut_finding(observation, 'major', 'observed_content_defect')]
    for mark, planned in zip(marks, expected):
        mark['planned_time_s'] = planned
        start, end = mark['time_range_s']
        mark['timing_status'] = 'shifted' if planned < start - .8 or planned > end + .8 else 'near_plan'
    different = [m['observation'] for m in marks if 'mismatch' in (m['coverage'], m['continuity'])]
    if different:
        observation = 'The cut shows the wrong coverage or a continuity break. ' + ' / '.join(different)
        return result, [_cut_finding(observation, 'major', 'observed_content_defect')]
    if any('unknown' in (m['coverage'], m['continuity']) for m in marks):
        observation = 'The samples bracket the cut but do not establish the intended framing or continuity.'
        return result, [_cut_finding(observation, 'uncertain', 'review_uncertain')]
    return result, []


def _state_signature(value):
    connectors = {'a', 'an', 'the', 'to', 'toward', 'towards'}
    return tuple(word for word in re.findall(r'\w+', str(value or '').casefold()) if word not in connectors)


def _same_continuous_action(a, b):
    """Recognize a literal matched handoff even if the director omitted its group tag."""
    prior_exit = _state_signature(a.get('exit_state'))
    return len(prior_exit) >= 3 and prior_exit == _state_signature(b.get('entry_state'))


def _shared_references(a, b, asset_specs):
    """Allow different character anchors with the same named set and prop references."""
    left = set(a.get('asset_ids', []))
    right = set(b.get('asset_ids', []))
    if len(left | right) > REFERENCE_LIMIT:
        return False
    if left == right:
        return True
    if (set(a.get('visible_roles') or []) == set(b.get('visible_roles') or [])
            or not asset_specs or not (left | right) <= asset_specs.keys()):
        return False
    def is_character(asset):
        return asset.get('character_role') or asset.get('role') in ('character', 'portrait')

    return all(is_character(asset_specs[asset]) for asset in left ^ right) and any(
        asset_specs[asset].get('role') in ('scene', 'set', 'location', 'environment') for asset in left & right)


def _group_bindings(a, b, *, permit_inferred, max_action_beats, asset_specs):
    """Qualify adjacent coverage and produce the smallest compatible binding union."""
    explicit = bool(a.get('generation_group')) and a['generation_group'] == b.get('generation_group')
    inferred = (permit_inferred and not (a.get('generation_group') or b.get('generation_group'))
                and _same_continuous_action(a, b))
    if not explicit and not inferred:
        return None
    if not a.get('scene_id') or a['scene_id'] != b.get('scene_id'):
        return None
    if inferred and any(row.get('dialogue') for row in (a, b)):
        return None
    if any(x.get(k) for x in (a, b) for k in ('camera_segments', 'offscreen_line_ids',
            'offscreen_voice_only_roles', 'sound_asset_ids', 'on_screen_text',
            'dialogue_timeline', 'state_checkpoints', 'screen_state')):
        return None
    if any(a.get(k) != b.get(k) for k in ('background_extras', 'excluded_asset_ids', 'absent_people')):
        return None
    if round(24 * (a['seconds'] + b['seconds'])) > VIDEO_MAX_FRAMES or not _shared_references(a,b,asset_specs):
        return None
    roles = list(dict.fromkeys([*(a.get('visible_roles') or []), *(b.get('visible_roles') or [])]))
    # Two stable roles cover shot/reaction and matched handoffs without packing a
    # new crowd, extra identities or unresolved off-screen staging into a take.
    if len(roles) > 2 or (inferred and set(a.get('visible_roles') or []) != set(b.get('visible_roles') or [])
                          and not set(a.get('asset_ids', [])) & set(b.get('asset_ids', []))):
        return None
    beat_counts = [len(row.get('action_beats') or []) for row in (a, b)]
    if bool(beat_counts[0]) != bool(beat_counts[1]) or sum(beat_counts) > max_action_beats:
        return None
    from .production_camera import ENDPOINT_ACTIONS, discover_contract
    if any((discover_contract(row) or {}).get('action_type') in ENDPOINT_ACTIONS for row in (a, b)):
        return None
    early = {k: v for k, v in (a.get('asset_requirements') or {}).items() if v}
    late = {k: v for k, v in (b.get('asset_requirements') or {}).items() if v}
    if early != late and not (inferred and not late and all(set(rule) == {'present'} for rule in early.values())):
        return None
    merged = {'asset_ids': list(dict.fromkeys([*a.get('asset_ids', []), *b.get('asset_ids', [])])),
              'visible_roles': roles}
    for field in ('character_states', 'character_stage_bindings', 'reference_views'):
        before, after = a.get(field) or {}, b.get(field) or {}
        conflicts = [k for k in before.keys() & after.keys() if before[k] != after[k]]
        if conflicts and (field != 'reference_views' or not inferred):
            return None
        if before or after:
            merged[field] = {**after, **before}
    return merged


def group_adjacent(rows, *, permit_inferred=False, max_action_beats=3, asset_specs=None):
    """Join compatible camera coverage without cutting or moving a literal line."""
    result = []
    index = 0
    while index < len(rows):
        row = rows[index]
        next_row = rows[index + 1] if index + 1 < len(rows) else None
        joined = (_group_bindings(row, next_row, permit_inferred=permit_inferred,
                                  max_action_beats=max_action_beats, asset_specs=asset_specs)
                  if next_row is not None else None)
        if joined:
            frame_count = lambda x: round(x['seconds'] * 24)
            total = frame_count(row) + frame_count(next_row)
            cuts = [{'weight': frame_count(x) - MIN_FRAMES, 'visible_roles': x.get('visible_roles', []),
                     **{k: x['render_spec'][k] for k in FIELDS}} for x in (row, next_row)]
            lines = [*(row.get('dialogue') or []), *(next_row.get('dialogue') or [])]
            if lines:
                first_count = len(row.get('dialogue') or [])
                cuts[0]['speech_lines'] = list(range(1, first_count + 1))
                cuts[1]['speech_lines'] = list(range(first_count + 1, len(lines) + 1))
                if any(frames > frame_count(source) for (_, frames), source in
                       zip(speech_layout(cuts, lines), (row, next_row))):
                    result.append(row)
                    index += 1
                    continue
            titles = [x.get('title') or x.get('id') or x['render_spec']['action'] for x in (row, next_row)]
            merged = {**row, **joined, 'title': ' / '.join(titles), 'seconds': total / 24,
                      'dialogue': lines, 'line_ids': [*row.get('line_ids', []), *next_row.get('line_ids', [])],
                      'exit_state': next_row.get('exit_state') or next_row['render_spec']['closing'],
                      'coverage_titles': titles}
            if row.get('id') and next_row.get('id'):
                merged['coverage_source_ids'] = [row['id'], next_row['id']]
            try:
                merged['camera_segments'] = normalize(cuts, merged)
                if lines:
                    for segment, source in zip(merged['camera_segments'], (row, next_row)):
                        available = frame_count(source) - segment['minimum_frames']
                        segment['weight'] = available or .1
                    if [last for _, last in frame_ranges(merged['camera_segments'], merged['seconds'])] != [frame_count(row), total]:
                        raise ValueError('Grouping would move an existing cut window')
                    normalize(merged['camera_segments'], merged)
            except ValueError:
                pass
            else:
                merged['render_spec'] = source_direction(merged['camera_segments'])
                merged['action'] = merged['render_spec']['action']
                if row.get('action_beats') or next_row.get('action_beats'):
                    merged['action_beats'] = [*(row.get('action_beats') or []), *(next_row.get('action_beats') or [])]
                merged['production_timing'] = {**row['production_timing'], 'planned_frames': total,
                    'minimum_frames': row['production_timing']['minimum_frames'] + next_row['production_timing']['minimum_frames'],
                    'available_frames': min(VIDEO_MAX_FRAMES, row['production_timing']['available_frames'] + next_row['production_timing']['available_frames']),
                    'action_s': row['production_timing']['action_s'] + next_row['production_timing']['action_s'],
                    'reaction_s': row['production_timing']['reaction_s'] + next_row['production_timing']['reaction_s'],
                    'hold_s': row['production_timing']['hold_s'] + next_row['production_timing']['hold_s'],
                    'cut_reason': row['production_timing']['cut_reason'] + ' / ' + next_row['production_timing']['cut_reason']}
                result.append(merged)
                index += 2
                continue
        result.append(row)
        index += 1
    return [{k: v for k, v in row.items() if k != 'generation_group'} for row in result]
