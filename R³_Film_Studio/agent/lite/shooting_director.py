"""Plan the photographed coverage inside one approved narrative clip."""
import hashlib
import json
from copy import deepcopy

from . import clip_structure, production_camera
from .storage import Unavailable

ROLE = """You are the shooting director and film editor for exactly one approved clip.
Your colleague, the story director, owns duration, story beats, cast, dialogue and entry/exit continuity.
Decide whose experience drives this moment. Stage the actors relative to a landmark; specify screen
direction, depth, hands, props and eyelines only where the viewer needs them. Choose how many setups
the event earns. A continuous reveal or shared reaction can deserve one unbroken take. A call
and response, an object changing hands or a private discovery can move the viewer to another angle.
At every internal cut identify the exact movement or sound that motivates it and the new information
visible afterward. Do not replay the action across the cut. Protect every literal dialogue occurrence
and its visible speaker. No coverage quota, decorative cuts or compulsory master shot.
Return {rationale, camera_segments:[{weight,visible_roles,opening,action,camera,closing,speech_lines,
cut_on,reveal}]}. Even a continuous take has one segment. All four direction fields are concise physical
English with no quotations or verbal directions. Use the exact registered names for visible_roles.
speech_lines are 1-based indices into this clip's dialogue; [] for silence. Assign each line exactly
once, in order. Keep the requested staging changes feasible inside the total time, with at least
1.25 seconds per setup and time for speech. Use only available subjects and assets."""

def direct(agent, clip):
    if not clip_structure.enabled(agent.config) or production_camera.route(clip, agent.config) == 'fl2va':
        return clip
    if (agent.config.get('director_handoff') and clip.get('director_beats') and clip.get('dialogue')
            and not any(clip.get(k) for k in ('camera_segments','camera_contract','dialogue_timeline','completion_split'))
            and callable(getattr(agent,'catalog',None))):
        clip=dict(clip,_performance_budget=clip_structure.performance_budget(clip,agent.catalog()))
    if agent.config.get('director_handoff') and (clip.get("camera_segments") or clip.get("approved_setup_count")==1):
        from .production_sound import lock_coverage
        return lock_coverage(clip, agent.catalog())
    from . import shot_intent,coverage_repair
    if agent.config.get("director_handoff"):clip=coverage_repair.coframed(agent,clip)
    original=deepcopy(clip) if agent.config.get('director_handoff') else clip
    if agent.config.get('director_handoff'):
        clip=shot_intent.stage(shot_intent.clean_reverse(shot_intent.screen_map(clip,getattr(agent,"source",""))))
    guidance = ROLE
    if not clip.get('visible_roles'):
        guidance += " The visible cast is empty. Every visible_roles is []. Show no people or body parts, including hands, even if someone appears in the next clip. Find coverage within the existing scenery or prop."
    if clip.get('dialogue'):
        guidance += (" Use speech_lines alone to indicate delivery. In opening/action/camera/closing never describe speaking, finishing a line, syllables, a moving mouth or the meaning of speech. Describe the physical action or facial posture. Each visible_roles must be a subset of this clip's visible_roles; never introduce an offscreen listener in a reverse. Keep the on-screen speaker framed throughout their assigned line.")
    guidance += " Trace the stimulus, who notices it, the answer, and the resulting shift in knowledge. For each beat decide whether the current viewpoint actually reveals it, or a different viewpoint makes its timing and meaning clearer. For reciprocal gestures and sound cues, separate the action owner from the observer at every beat. Make ownership unambiguous by isolating the active hand and its surface when appropriate. Describe the resting hand and fixed position of the listener, preserve the bank/boat or other spatial landmark across the cut, and never replay the first actor's movement in the reply. For counted sounds specify separate impact counts and intervening stillness. Use exact screen_names for people in English directions. Let unbroken physical transformations remain legible. No target shot count. Camera words in technical fallback fields do not determine coverage."
    brief = {k: v for k, v in clip.items() if k not in ('render_spec','camera_segments','production_timing','timing')}
    if clip.get('director_beats'):
        from . import director_handoff
        from .coverage_fix import target
        if target(clip):
            brief['critical_transition'] = target(clip)
        brief['approved_staging'] = clip['render_spec']
        brief['shooting_points'] = dict(enumerate(director_handoff.coverage_points(clip),1))
        # One output schema: previously both prose fields and point IDs were requested.
        guidance = """You are the on-set director and editor. Plan coverage for this clip only.
Use the supplied shooting_points as the immutable sequence of photographed actions and results.
Return {"rationale":"why this coverage reveals the event","camera_segments":[{"point_ids":[1,2],
"weight":1,"size":"medium","angle":"eye level","move":"static","visible_roles":[],"speech_lines":[],
"cut_on":"","reveal":""}]}. The example is syntax only. Use as many setups as the action earns.
Every numbered point occurs exactly once in order. One setup may cover all points. Consider changing
viewpoint at a reply, a physical transfer, or a character noticing evidence. Hold a continuous process if the
change is best seen in one frame. Each actual cut specifies its trigger and what becomes newly visible.
For each setup, name the cast actually visible, using the registered role names, and give the line indices
this setup owns. Each spoken line must fit in its assigned setup with its on-camera speaker visible.
Do not rewrite action or invent people, props or positions. Size, angle and move must be selected from:
""" + str({'size':director_handoff.SIZES,'angle':director_handoff.ANGLES,'move':director_handoff.MOVES})
    guidance += (
        " Work backward from the decision: identify which visible evidence changes the next action and which "
        "character sees or hears it. Use an insert when a small object or an occluded action cannot be read "
        "from the current setup. Use a reaction or reverse only when it changes whose viewpoint matters. "
        "A readable continuous process or a changing relationship in one frame may stay unbroken. Keep "
        "each movement, reaction, or reveal in one setup and do not repeat the event on either side of a cut. "
        "For every setup after the first, cut_on gives the previous setup's physical trigger and reveal "
        "gives the first newly readable fact in the incoming setup. Leave those fields empty on the first. "
        "Use brief English physical descriptions without quoted words, inferred motives, or additional dialogue."
    )
    if agent.config.get('director_handoff'):
        from .continuity import GUIDE
        from . import narrative
        from .coverage_fix import SHOOT
        from . import sound_stage
        from . import short_form
        if short_form.active(getattr(agent,'source',''),agent.config):
            guidance+=short_form.LOCAL
            brief['rhythm_risks']=short_form.risk([clip])
            if clip.get('id')=='clip_001' and clip.get('dialogue'):
                guidance+=' Start on the first line in progress of the first action. No establishing delay.'
        guidance += sound_stage.COVERAGE
        guidance += GUIDE + narrative.SHOOT + SHOOT
        brief['preceding_cut'] = narrative.cut_context(getattr(getattr(agent,'s',None),'data',{}).get('selected',[]))
    from . import coverage_handoff as hand
    if agent.config.get('director_handoff'):
        guidance += hand.NOTE
        guidance += " Use the same clock as the cast below. Reserve full line windows and silent action time. For an approach followed by a sudden stop, keep the closing distance, brake and recoil in one continuous setup, then cut on the settled reaction if needed. Never use a line, sound or mouth motion as a cut cue. Anchor it to an actual visible change."

        brief.update(hand.brief(clip))
        brief['planned_frames']=brief['available_frames']
        brief['available_frames']=shot_intent.allowance(agent,clip)
        guidance += """
The preferred length is planned_frames. available_frames includes verified time you may
borrow for a meaningful reaction or insert. Use the smallest necessary extension.
Consider the countershot, a proof insert and the witness reaction before settling on a
master. Decide what changes the audience's understanding. Explain in rationale why an
uninterrupted view can show both cause and consequence if you choose one setup.
Keep continuous contact, transformations and intentionally quiet beats legible. If a change
of speaker shifts the balance, prefer a reverse angle on the reply. A two-shot is one
composition. Cover all numbered points in order without repeats, with no spoken text
in the optics. An offscreen reply never makes its owner visible. Respect entry prop states.
"""
        if clip.get('director_beats') and short_form.active(getattr(agent,'source',''),agent.config):
            guidance += ' Use ONLY point_ids, weight, size, angle, move, visible_roles, speech_lines, cut_on, reveal in a setup. Place a setup boundary at a new physical discovery. Keep gestures with the corresponding local speaker. Give an in-frame person their visible role even when silent. Cut notes must be English visual fragments, never speech, verbal summaries, timing or body instructions. Use only registered roles. No invented prose for opening, action or closing. Use only local_lines keys once in order.'
            brief['line_order']=[{'local':k,'owner':v['speaker']} for k,v in brief['local_lines'].items()]
    identity = [guidance, brief] if guidance != ROLE else clip
    key = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    name = 'shooting_director_' + clip['id'] + '_' + key
    def validate(reply):
        try:
            normalized=coverage_repair.clean(reply,clip)
            cuts=validate_normal(normalized)
        except (AttributeError,IndexError,OverflowError) as exc:
            raise ValueError('Malformed setup fields') from exc
        if normalized!=reply and callable(getattr(agent.s,'event',None)):
            agent.s.event('shooting_director_normalized',clip_id=clip['id'])
        return cuts
    def validate_normal(reply):
        raw = reply.get('camera_segments')
        if not isinstance(raw, list) or not raw or not isinstance(reply.get('rationale'), str) or not reply['rationale'].strip():
            raise ValueError('Explain the coverage choice and provide at least one setup.')
        if len(raw)==1 and isinstance(raw[0],dict) and 'speech_lines' not in raw[0] and clip.get('director_beats'):
            raw=[dict(raw[0],speech_lines=list(range(1,len(clip.get('dialogue') or [])+1)))]
        if (clip.get('director_beats') and len(raw)>1 and all(isinstance(x,dict) and
                isinstance(x.get('speech_lines',[]),list) for x in raw)):
            seen=[i for x in raw for i in x.get('speech_lines',[])]
            if all(type(i)==int for i in seen) and seen==list(range(1,len(clip.get('dialogue') or [])+1)):
                raw=[dict(x,speech_lines=x.get('speech_lines',[])) for x in raw]
        if any(not isinstance(row, dict) or not isinstance(row.get('speech_lines'), list) for row in raw):
            raise ValueError('Every setup needs speech_lines, including [] for silence.')
        # Accept an explicitly outgoing cut convention only if every boundary is present.
        def boundary(row):
            return all(isinstance(row.get(k), str) and row[k].strip() for k in ('cut_on', 'reveal'))
        if len(raw) > 1 and not boundary(raw[-1]) and all(boundary(row) for row in raw[:-1]):
            raw = [dict(row) for row in raw]
            for i in range(len(raw) - 1, 0, -1):
                raw[i].update({k:raw[i-1][k] for k in ('cut_on', 'reveal')})
        aliases = {alias: role for role, alias in (clip.get('screen_names') or {}).items()
                   if role in (clip.get('visible_roles') or []) and isinstance(alias, str)}
        raw = [dict(row) for row in raw]
        for row in raw:
            roles = row.get('visible_roles')
            if isinstance(roles, list):
                normalized=[aliases.get(role,role) if isinstance(role,str) else role for role in roles]
                # Membership is a set of registered role IDs. The physical beats
                # retain all appearances, including mirrored or dual presences.
                if all(isinstance(role,str) and role in (clip.get('visible_roles') or []) for role in normalized):
                    normalized=list(dict.fromkeys(normalized))
                row['visible_roles']=normalized
        fitted=clip
        if agent.config.get('director_handoff'):
            raw=hand.prepare(raw,clip)
            from . import readiness
            readiness.physical_close(agent,clip,raw)
            fitted=hand.fit(agent,clip,raw)
            raw=readiness.reaction_fit(agent,fitted,raw)
        elif clip.get('director_beats'):
            director_handoff.localize_speech_lines(raw, clip)
            raw = director_handoff.photograph(clip, raw)
        cuts = clip_structure.normalize(raw, fitted, allow_single=True)
        from . import short_form
        if (clip.get('id')=='clip_001' and not clip.get('camera_segments') and
                short_form.active(getattr(agent,'source',''),agent.config)):
            cuts=short_form.opening_weights(fitted,cuts)
        if len(cuts)>1 and fitted.get('_performance_budget'):
            clip_structure.speech_timeline(dict(fitted,camera_segments=cuts),fitted['_performance_budget'])
        if any(not row.get('cut_on') or not row.get('reveal') for row in cuts[1:]):
            raise ValueError('Each change of setup needs a physical cut trigger and a new reveal.')
        return {'rationale': reply['rationale'], 'camera_segments': cuts, **({'fitted_seconds':fitted['seconds']} if fitted is not clip else {})}
    def propose():
        return agent.models.json(name, guidance, {'approved_clip': brief},
            provider=agent.config.get('studio_routes', {}).get('writer', 'doubao'),
            max_tokens=4200, validate=validate)
    try:
        decision = agent.artifact(name, propose)
    except Unavailable as exc:
        from .preparation import InvalidReply
        if not isinstance(exc,InvalidReply) and not str(exc).startswith('Three retained model-structure replies require attention: ' + name + ':'):
            raise
        decision = {'use_approved_coverage': True, 'reason': str(exc)}
        agent.artifact(name, lambda: decision)
    from .coverage_fix import detail
    if decision.get('use_approved_coverage'):
        return coverage_repair.original(agent,original,decision.get('reason','retained original storyboard'))
    cuts = decision['camera_segments']
    result = deepcopy(clip)
    if 'fitted_seconds' in decision:
        result['seconds']=decision['fitted_seconds']
        result['coverage_duration']={'original':clip['seconds'],'reason':'per_setup_speech_and_visible_reaction'}
    result['render_spec'] = clip_structure.source_direction(cuts)
    if len(cuts) > 1:
        result['camera_segments'] = cuts
    else:
        result.pop('camera_segments', None)
    return detail(result) if agent.config.get("director_handoff") else result
