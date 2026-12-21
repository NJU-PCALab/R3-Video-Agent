"""Physical coverage between the two directors, the renderer and the visual observer."""
from copy import deepcopy
import re

PLAN = """
In a continuing exchange carry the established screen sides, eyelines and walking direction
from the outgoing view into the next opening. Show the stop or turn before starting a held
pose. Stage an axis crossing on screen, or reorient with a neutral view before the reversal.
Preserve the geometry of an encounter. Stage both actors on a clear shared plane.
Only for an approach: keep landmarks out of the line of motion, show braking when scripted.
For a prop changing hands, stage the original holder, receiver taking the weight and
the empty releasing hand. For an offer that is refused, keep the original holder.
Carry the last verified prop state into the next clip. Never reset a damaged object.
Specify an actual collision only when scripted. For each key_action repeat its physical
facts in director_beats, including the intermediate change. Carry the final pose to the
next clip; never restage the departure. Protect the identities of actors, objects and shadows.
Describe each action and result as a visible pose or change. Do not translate
or summarize lines, amounts, dates, promises or explanations in the shot
description. For a spoken revelation show only the face, posture, prop or
response that changes. The host supplies the actual utterance exactly once.
Separate physical facts from optics. For a causal contact, show the approach, actual
contact and visible consequence in order. A reaction line follows its cause. Do not
bury camera directions or speech commentary in action/result. Do not hide the speaking
face behind a foreground shoulder. Register each visible participant, including a
listener in focus. For an essential physical change add key_action:{before,contact,after}
with three short, directly observable English facts. Omit it for dialogue alone."""
SHOOT = """
Use the observed exit pose and direction in preceding_cut when known. Keep opposing looks
consistent in singles. If placement is unknown, establish the line with a shared view.
A cut may change scale without sending the actors back to an earlier position.
Keep the last approach and the irreversible change in the SAME setup. Cut before
the motion starts or once it settles. For a near miss keep both torsos and the narrowing
gap readable throughout, with the landmark in the background. Do not turn stopping into
crossing, departing together into splitting up, or holding into a second attempt.
For a critical contact, show the approach and contact together before the reaction.
If the speaker's face and the point of contact require different scales, give the
detail its own silent setup and put the reaction line on the next view. Do not turn
a maintained state into a second contact. No shot count quota."""
REVIEW = """
For each requested key action return action_evidence:{status:"observed|missed|unknown",
before:{frame,observation},contact:{frame,observation},after:{frame,observation}}.
Use actual CURRENT sampled frame indices only. Identify the actor, surface or recipient,
and the concrete visible change. A reaction alone cannot establish the event. Never infer contact from dialogue. For missed, describe
contrary visible evidence across the interval. Occlusion or sparse sampling is unknown.
When an event is clearly contradicted throughout a visible interval give sampled before
and after indices, and the closest contrary sample for contact, or null if never present.
"""
FLOOR_REVIEW = """
For a shoe on another person's cast shadow, trace the target band back to its
owner's shoe, not to the stepping shoe. Describe the paving immediately beyond
the toe. The toe must hide part of that band. Bright paving between footwear
is required, but bright paving between toe and target band is a MISS. Compare
the closest approach with the preceding and following views. For a moving pair's
shadow insert, name which shoe occludes which edge, trace the band to the other
shoe, and describe the ground just beyond the toe in the same contact sample.
Do not assume both shadows merge. If any element is not visible, return unknown. If the edge cannot
be resolved use unknown. For a stride change identify who leads before the step,
whose step shortens and whether the pair draws level. Hidden legs alone cannot
prove a shorter step. Report visible contradictions separately from occlusion.
"""
REVIEW += """
A foreground object in the middle of a view is not evidence of a new setup. Follow
the background and both outlines across the interval. Flag duplicate bodies, unmotivated background copies and physically impossible overlaps."""

def exchanges(clip):
    if not clip.get('director_beats') or len(clip.get('visible_roles') or [])!=2 or clip.get('camera_contract'):
        return False
    key=clip.get('key_action') or {}
    if not isinstance(key,dict) or not all(fact(key.get(k)) for k in ('before','contact','after')):return False
    words=' '.join(str(x.get('action','')) for x in clip['director_beats'] if isinstance(x,dict))
    if re.search(r'\b(?:no|not|never|refus\w*|tries|fails?|without|pretend\w*|avoid\w*|retract\w*|declin\w*)\b',words+' '+' '.join(key[k] for k in ('before','contact','after')),re.I):return False
    return bool(re.search(r'\b(?:hands? over|passes? (?:the|her|his|a)\b[^.;]{1,40}\bto|transfers?)\b',words,re.I)
                and re.search(r'\b(?:takes?|receives?|accepts?|holds?|grips?|holding|grasps?)\b',key['after'],re.I))

def evidence_guide(clip):
    more=FLOOR_REVIEW if needs_floor(clip) or contact_view(clip) or walking_insert(clip) is not None else ''
    if exchanges(clip):
        more+=' Identify which hand originally holds the object, who receives it and who has let go. An extended offer alone cannot prove transfer. If the end holder cannot be seen return unknown.'
    return REVIEW+more

def physical(text):
    """Trim incidental delivery tags only. Literal dialogue still goes through visual_only."""
    text = re.sub(r'\s+while speaking(?: (?:his|her|their|the) (?:assigned )?lines?)?(?=[,.;]|$)', '', text, flags=re.I)
    text = re.sub(r'\b(\w+) has finished (?:asking (?:his|her|their) question|speaking),\s*(?:still )?(\w+ing)\b',
                  r'\1 is \2', text, flags=re.I)
    text = re.sub(r'\s+waiting to respond(?=[,.;]|$)', '', text, flags=re.I)
    text = re.sub(r'^(?:the )?camera (?:stays|is|remains) framed [^;]+;\s*(?=\w)', '', text, flags=re.I)
    text = re.sub(r'^(?:static )?(?:medium |extreme )?(?:wide shot|close[- ]up|medium shot)\b[^;]+;\s*(?=\w)', '', text, flags=re.I)
    text = re.sub(r'\binitiates the ([\w -]+) verbally\b', r'signals the start of the \1', text, flags=re.I)
    from .dialogue_integrity import photograph_only
    return photograph_only(text.strip()) or 'Keep the established pose.'

def split_beats(spec, cuts=None):
    """Only use new facts. Re-negotiate coverage, never splice stale actions back."""
    if cuts:
        return [dict(action=c['action'],result=c['closing']) for c in cuts]
    parts = re.split(r'(?<=[.!?;])\s+(?=[A-Z])|,\s+then\s+(?=[A-Z])',spec['action'].strip())
    parts.append(spec['closing'])
    return [dict(action=parts[i],result=' '.join(parts[i+1:] if i+3>=len(parts) else [parts[i+1]]))
            for i in range(0,len(parts)-1,2)]

def fact(text):
    return isinstance(text,str) and 3<=len(text.strip())<=350 and not re.search(r'[<>\[\]\u3400-\u9fff]|["“”]',text)

def target(clip):
    if not clip.get('director_beats'):
        return None
    key = clip.get('key_action')
    if isinstance(key,dict) and all(fact(key.get(k)) for k in ('before','contact','after')):
        return {k:key[k] for k in ('before','contact','after')}
    from .coverage_handoff import transition
    movement=transition(clip)
    if movement:return movement
    action = ' '.join(b['action']+' '+b['result'] for b in clip['director_beats'])
    if re.search(r'\b(?:steps? (?:on|onto)|(?:puts?|places?|plants?)\b[^.;]{0,35}\b(?:foot|toe|shoe|heel)\b[^.;]{0,12}\bon(?:to)?)\b',action,re.I):
        return dict(before='Foot separated from the target',contact='Foot lands on the specified target in view',
                    after='The changed position and immediate reaction are visible')
    if re.search(r'\b(?:hands over|transfers|passes the \w+ to|inserts the \w+ into|plugs the \w+ into)\b',action,re.I):
        return dict(before='Show initial holder and destination',contact='Visible contact at the intended destination',
                    after='Show new holder or final seated position')
    return None

def needs_floor(clip):
    text=' '.join(b['action'] for b in clip.get('director_beats') or [])
    return bool(re.search(r'\b(?:foot|toe|shoe|heel|feet)\b.{0,65}\b(?:shadow|floor|ground|pedal|step|line|stone|edge)\b',text,re.I))

def detail(clip):
    """Isolate a physical stimulus before a distinct responding actor, not simultaneous speech."""
    from . import clip_structure as cs
    if (not target(clip) or not needs_floor(clip) or len(clip.get('dialogue') or [])!=1 or
        clip.get('dialogue_timeline') or clip.get('completion_split') or
        (clip.get('camera_segments') and len(clip['camera_segments'])>1)):
        return clip
    speaker=clip.get('screen_names',{}).get(clip['dialogue'][0]['speaker'])
    if (not speaker or len(clip.get('visible_roles',[]))!=2 or clip['dialogue'][0]['speaker'] not in clip.get('visible_roles',[])
        or clip['dialogue'][0].get('on_screen_or_offscreen','on_screen')!='on_screen'):return clip
    spec=clip['render_spec']
    parts=re.split(r'(?<=[.;])\s+(?='+re.escape(speaker)+r'\s+(?:stops|recoils|freezes|turns|looks|flinches|pauses|steps back)\b)',spec['action'],maxsplit=1,flags=re.I)
    if len(parts)!=2 or not needs_floor({'director_beats':[{'action':parts[0]}]}):return clip
    # The insert must name the receiver. Keep the preceding glance on camera.
    # Keep both named subjects bound even when only their feet can be seen.
    first=re.sub(r'^(.+?) glances down at [^,;]+, then ',r'\1 ',parts[0])
    lead=[]
    if first!=parts[0]:
        if 'shadow' in parts[0].lower() and speaker+"'s shadow" not in parts[0]:return clip
        lead=[dict(weight=.5,visible_roles=clip['visible_roles'],speech_lines=[],
                   opening=spec['opening'],action=parts[0].split(', then ')[0],
                   closing='The gaze settles on the landing point.',camera='Eye level medium wide view of both walkers.')]
        first=re.sub(r'\bon the shadow\b','on '+speaker+"'s shadow",first,flags=re.I)
    rows=lead+[dict(weight=1,visible_roles=clip['visible_roles'],speech_lines=[],
               cut_on='The downward glance lands.',reveal='The leading foot approaches the exact landing point.',
               opening='The leading shoe starts clear of the target. Keep both pairs of shoes distinct.',
               action=first,closing='The sole settles visibly on the target and stays there.',
               camera='Locked low oblique detail of the approaching shoe and its landing surface in one frame.'),
          dict(weight=1.6,visible_roles=clip['visible_roles'],speech_lines=[1],
               cut_on='The foot makes contact.',reveal=speaker+' reacts immediately.',
               opening='Same axis. The new foot position is maintained.',action=parts[1].removesuffix(spec['closing']).strip() or parts[1],
               camera='Static full-length two-shot with '+speaker+' clearly facing into frame.',
               closing=spec['closing'])]
    try:
        cuts=cs.normalize(rows,clip)
        from .content import speech_budget
        cs.speech_timeline(dict(clip,camera_segments=cuts),speech_budget(clip,[])['utterances'])
    except ValueError:
        return clip
    return dict(clip,camera_segments=cuts,render_spec=cs.source_direction(cuts),coverage_insert=True)

def replan(before,changes):
    spec=changes.get('render_spec')
    old=before.get('render_spec',{})
    if not before.get('director_beats'):return True
    if not no_extra_faces(before,{'opening':changes.get('entry_state',''),'closing':changes.get('exit_state','')}):return False
    if not spec:return True
    if not no_extra_faces(before,spec):return False
    if target(before) and any(spec.get(k)!=old.get(k) for k in ('action','closing')):
        return False
    if spec['action']==old.get('action'):
        beats=deepcopy(before['director_beats'])
        if spec['closing']!=old.get('closing'):beats[-1]['result']=spec['closing']
    else:
        beats=split_beats(spec,changes.get('camera_segments'))
        if len(beats)<len(before['director_beats']):return False

    changes['director_beats']=beats
    return True

def optics(text):
    """Parse bounded optics. Do not copy untrusted camera prose into a frozen scene."""
    if not isinstance(text,str):return ''
    text=re.sub(r'[-_]+',' ',text.lower())
    def token(pattern,default):
        match=re.search(r'\b(?:'+pattern+r')\b',text)
        return match[0] if match else default
    size=token('extreme close up|medium close up|medium wide|wide|close up|medium|insert','')
    if not size:return ''
    angle=token('low angle|high angle|eye level|overhead|profile|three quarter|oblique','low angle' if 'low ' in text else 'eye level')
    move=token('static|locked|tracking|push in|pull back|tilt(?: up| down)?|pan(?: left| right)?','static')
    return f'{size.capitalize()} shot, {angle}, {move}.'

def repair_music(issues, config):
    """Only the last evaluated candidate and explicit no-score policy can authorize this."""
    if not isinstance(config,dict) or (config.get('editing_policy') or {}).get('background_music') != 'none':
        return False
    return any(isinstance(row,dict) and row.get('state','open') == 'open'
               and row.get('role') == 'audiovisual' and row.get('category') == 'unexpected_music'
               and row.get('severity') in ('major','critical') and row.get('kind') != 'review_uncertain'
               for row in (issues or ()))


def sound_direction(plan, config):
    retry = plan.get('coverage_retry') or {}
    if retry.get('repair_ambience') is True and (config.get('editing_policy') or {}).get('background_music')=='none' and type(retry.get('take')) is int and retry['take']>=2:
        return (' Use steady unpitched room or exterior tone between physical effects.' if retry['take']==2
                else ' Keep a nearly silent location bed. Only synchronized movement sounds rise above it, then settle.')
    if retry.get('repair_music') is not True or (config.get('editing_policy') or {}).get('background_music') != 'none':
        return ''
    take = retry.get('take')
    if type(take) is not int or take < 2:
        return ''
    if take == 2:
        return (' Keep the same faint, unpitched location noise under each pause, '
                'across every cut and after the final line. Let silence between words stay quiet.')
    return (' Record dry production sound. Keep gaps nearly silent at the same noise floor. '
            'Only brief, action-synchronous foley may rise above that floor between lines. '
            'Keep reaction shots and the last frame acoustically still.')


def extra_speech(clip,issues,config):
    # Activate only for a confirmed open finding, never for uncertain or missing evidence.
    return bool((config or {}).get('director_handoff') and clip.get('dialogue') and
                any(isinstance(f,dict) and f.get('state','open')=='open' and
                    f.get('severity') in ('major','critical') and
                    f.get('category')=='unexpected_speech' for f in issues or []))

def repair_silent_track(clip, issues, config):
    """Do not infer speech from a low ASR confidence score or generic sync defect."""
    return bool((config or {}).get('director_handoff') and not clip.get('dialogue')
                and any(isinstance(f,dict) and f.get('state','open')=='open'
                    and f.get('kind')=='observed_content_defect'
                    and f.get('role') in ('audiovisual','audio')
                    and f.get('severity') in ('major','critical')
                    and f.get('category')=='unexpected_speech' for f in issues or ()))

def silent_performance(clip, plan, body):
    # Only approved silent physical scenes. A prescribed breath, laugh, oral
    # gesture, etc. must remain possible. Never insert a face into an insert.
    if clip.get('dialogue') or not clip.get('director_beats'):
        return '', ''
    retry = plan.get('coverage_retry') or {}
    take = retry.get('take')
    retrying = retry.get('repair_silent_track') is True and type(take) is int and take >= 2
    visible = bool(clip.get('visible_roles')) and not clip.get('silent_pickup')
    performing = ' '.join([body]+[str(clip.get(k) or '') for k in (
        'render_spec','camera_segments','director_beats','nonverbal_sounds',
        'nonverbal_cues','performance_cues','foley','sound_design','action_beats','audio_events')])
    if re.search(r'\b(?:lips?|mouth\w*|tongue|teeth|jaw|yawn\w*|chew\w*|eat\w*|bit(?:e[sd]?|ing)|sip\w*|drink\w*|smil\w*|grin\w*|sob\w*|tears?|weep\w*|cr(?:y|ies|ying)|cough\w*|sneeze\w*|breath\w*|exhal\w*|inhal\w*|pant\w*|chuckl\w*|giggl\w*|laugh\w*|gasp\w*|sighs?|sighing|whistl\w*|blow\w*|kiss\w*|winces?|grimac\w*)\b|笑|哭|叹|喘|呼吸|咳|呵气', performing,re.I):
        return '', ''
    visual=''
    if visible:
        visual = 'Keep lips gently closed throughout. Play the beat through gaze and body movement.'
        if retrying:
            visual = ('Lips stay sealed from the first frame to the last. Let the eyes and posture carry the reaction.'
                      if take==2 else 'Keep the jaw still and lips together throughout. Stage the change through physical movement alone.')
    if not retrying:
        return visual,''
    return visual, (' Keep only low, steady location noise and the specified physical effects through the last frame.'
                    if take==2 else ' A quiet environmental bed runs edge to edge. Only the specified physical cues briefly rise above it, then immediately decay.')

def revision(plan,clip,take,issues=(),config=None):
    if take<2 or not clip.get('director_beats'):return {}
    return {'coverage_retry':{'take':take,
                              **({'repair_silent_track':True} if repair_silent_track(clip,issues,config) else {}),
                              **({'stop_extra_speech':True} if extra_speech(clip,issues,config) else {}),
                              **({('repair_music' if clip.get('dialogue') else 'repair_ambience'):True}
                                 if repair_music(issues,config) and (clip.get('dialogue') or config.get('director_handoff')) and not clip.get('camera_contract') else {}),
                              'camera':optics((plan.get('render_spec') or {}).get('camera') if isinstance(plan.get('render_spec'),dict) else ''),
                              'emphasis':plan.get('framing_emphasis') if plan.get('framing_emphasis') in ('action','result') else 'action'}}

def walking_insert(clip):
    """Require corroboration from the protected contact, stride beat and one silent insert."""
    if clip.get('camera_contract') or clip.get('silent_pickup') or len(clip.get('visible_roles') or [])!=2:
        return None
    key=clip.get('key_action')
    if not isinstance(key,dict) or not all(fact(key.get(k)) for k in ('before','contact','after')):
        return None
    avoid=r'\b(?:avoid\w*|never|not|no|miss\w*|pretend\w*|tr(?:y|ies)|fails?|almost|own|near|without|beside|short of|stop\w* short)\b'
    contact=re.split(r'\bwithout touching (?:his|her|their|the other)\b[^.]{0,16}\b(?:shoes?|feet|foot|sneakers?)\b',key['contact'],flags=re.I)[0]
    if re.search(avoid,contact,re.I) or not re.search(r'\b(?:toe|shoe|foot)\b.{0,24}\b(?:covers?|overlaps?|lands? on|presses? on|steps? on)\b.{0,32}\bshadow\b',contact,re.I):
        return None
    if not re.search(r'\b(?:side by side|walking|walk|stride|in step|walks|abreast)\b',key['after'],re.I):
        return None
    beats=[str(t.get('action','')) for t in clip.get('director_beats') or [] if isinstance(t,dict)]
    if not any(re.search(r'\bshadow\b.{0,44}\bacross\b.{0,25}\b(?:path|lane|way)\b',t,re.I) and not re.search(avoid,t,re.I) for t in beats):
        return None
    hits=[]
    for index,seg in enumerate(clip.get('camera_segments') or []):
        if not isinstance(seg,dict) or seg.get('speech_lines')!=[] or set(seg.get('visible_roles') or [])!=set(clip['visible_roles']):
            continue
        action=str(seg.get('action',''))
        if re.search(avoid,action,re.I) or not re.search(r'\b(?:overhead|insert|detail)\b',str(seg.get('camera','')),re.I):
            continue
        if re.search(r'\b(?:steps?|plants?|places?|lands?)\b[^.;]{0,36}\b(?:shoe|foot|toe)\b[^.;]{0,25}\bon(?:to)?\b[^.;]{0,40}\bshadow\b',action,re.I):
            hits.append(index)
    return hits[0] if len(hits)==1 else None

def insert_blocking(clip,index,take):
    if walking_insert(clip)!=index:return ''
    return (' Keep the source shoe, its unbroken diagonal shadow across the adjacent lane and the incoming toe together in this view. '
            'Start just before contact on bright paving. As they keep walking the toe crosses the edge and hides part of that band. '
            'Show the same shadow beyond the toe with clear space between shoes.'
            + (' Hold the contact in the center of the frame for a beat.' if take==2 else
               ' Keep both edges of the cast band visible throughout the step.' if take==3 else ''))

def grounded_insert(observation):
    # Repeating the target in a caption cannot establish geometric contact.
    o=' '.join(observation.lower().split())
    return (not re.search(r'\b(?:not|never|no visible|no overlap|cannot|unclear|unconfirmed|uncertain|appears to|seems to|sunlit gap|bright gap|gap remains|next to|short of)\b',o)
            and bool(re.search(r'\b(?:foot|toe|shoe|sole|forefoot)\b.{0,34}\b(?:occludes?|hides?|blocks?|covers?|overlaps?|obscures?)\b.{0,42}\b(?:band|shadow|edge)\b',o))
            and bool(re.search(r'\b(?:connected|joins?|trac\w*|unbroken|continuous\w*|extends?|runs?)\b.{0,54}\b(?:shoe|sneaker|heel|foot|boot)\b',o))
            and bool(re.search(r'\b(?:shadow|band|dark\w*)\b.{0,45}\b(?:beyond|past|both sides|far side)\b',o)))

def contact_view(clip):
    # Use only an explicitly approved positive action, never arbitrary planner prose.
    if not clip.get('director_beats') or clip.get('camera_contract') or len(clip.get('visible_roles') or [])!=2:
        return ''
    key=clip.get('key_action')
    if not isinstance(key,dict) or not all(fact(key.get(k)) for k in ('before','contact','after')):
        return ''
    action=' '.join(str(t.get('action','')) for t in clip['director_beats'])
    if re.search(r"\b(?:avoid\w*|without|never|not|miss\w*|pretends?|tries|fails?)\b",action,re.I):return ''
    if (re.search(r"\b(?:toe|shoe|foot)\b.{0,24}\b(?:covers?|overlaps?|lands? on|presses? on|steps? on)",key['contact'],re.I)
        and re.search(r"\b(?:steps?|plants?|places?)\b[^.;]{0,70}\bon(?:to)?\b[^.;]{0,55}\bshadow\b",action,re.I)
        and re.search(r"\bshadow\b[^.;]{0,54}\b(?:shoe|foot|sneaker|boot)\b",(clip.get('render_spec') or {}).get('opening',''),re.I)):
        return 'shadow'
    if (not clip.get('camera_segments') and re.search(r'\bahead\b',key['before'],re.I)
        and re.search(r'\b(?:shorter|shortens?)\b',key['contact'],re.I)
        and re.search(r'\b(?:level|abreast|in step)\b',key['after'],re.I)
        and re.search(r'\bshortens?\b[^.;]{0,30}\b(?:stride|step)\b',action,re.I)):
        return 'stride'
    return ''

def contact_direction(clip,take):
    kind=contact_view(clip)
    if exchanges(clip):
        return ('At the planned handoff, keep a single object and both grips visible through the release. '
                'Carry the new holder across the cut.' + (' Keep the receiving hand clear of foreground occlusion.' if take==2 else ''))
    if kind=='shadow':
        return ('On the planned step, the moving toe crosses the boundary well INTO the other person’s cast shadow. '
                'The toe hides a section of the dark band; that band continues unbroken from under the toe to the stationary shoe. '
                'The shoes stay far apart. No sunlit sliver separates toe and shadow. Hold this overlap until the planned release.'
                + (' Frame the broad middle of the band under the forefoot.' if take==2 else
                   ' Show the far boundary still dark beyond the planted toe.' if take else ''))
    if kind=='stride':
        return ('Keep the pair walking in one direction past a fixed landmark in the established setting. '
                'Keep the initial lead until the planned shorter step. The leader places the next foot half as far forward; '
                'the trailing walker catches up without overtaking. End shoulder to shoulder in motion.')
    return ''

def lens(camera,clip,plan,index=0):
    retry=plan.get('coverage_retry') or {}
    cuts=clip.get('camera_segments') or []
    if clip.get('silent_pickup'):return camera
    if contact_view(clip)=='stride':
        side={2:'Oblique side tracking',3:'Low three-quarter side tracking'}.get(retry.get('take'),'Side tracking')
        return side+' full-length two-shot. Keep both faces and both sets of feet in frame against the passing ground, in separate lanes.'
    if not cuts and needs_floor(clip):
        # A standing pose may be carried below the frame. A moving foot must remain visible.
        if re.search(r'\b(?:steps?|places?|plants?|brushing|brushes|slides|taps)\b',' '.join(b['action'] for b in clip['director_beats']),re.I):
            camera='Locked full-length two-shot with faces and the ground plane visible.' if len(clip.get('visible_roles',[]))==2 else 'Full-length view including the ground plane.'
            if retry:
                angle='low diagonal' if retry['take']%2==0 else 'side-on'
                camera=f'Stable {angle} full-length view, faces clear, feet separated against the ground.'
            return camera
    if index==0 and cuts and not retry:
        from .coverage_handoff import transition
        if transition(clip) and re.search(r'\bpivot\b',transition(clip)['contact']):
            return 'Static full-length wide shot, both paths diverging in frame, both faces and lifted feet visible together.'
    if not retry:return camera
    if cuts:
        raw=plan.get('camera_amendments')
        change=optics(raw[index].get('camera')) if isinstance(raw,list) and len(raw)==len(cuts) and isinstance(raw[index],dict) else ''
        if clip.get('coverage_insert') and index==len(cuts)-2:
            return ('Overhead close detail of both shoes against the exact contact surface.' if retry['take']%2==0
                    else 'Static side detail of the leading toe against the target edge.')
    else:change=retry.get('camera')
    next_view=change or optics(camera) or camera
    from .shot_intent import lens as preserve_axis
    next_view=preserve_axis(camera,next_view)
    focus='final position' if retry.get('emphasis')=='result' else 'point of action'
    return next_view.rstrip('. ')+('. Keep the '+focus+' unobstructed against a plain area of the scene.' if retry['take']%2==0 else '. Separate the '+focus+' from foreground silhouettes using deeper focus.')

def safe_opening(value,clip):
    if not clip.get('dialogue') and clip.get('director_beats') and isinstance(value,str):
        value=re.sub(r"^([A-Za-z]+) has (?:just )?finished (?:recalling|recounting|describing) [A-Za-z '’-]{1,72},\s*(?=(?:reaches|steps|turns|lifts|takes|stands|walks|holds)\b)",r"\1 ",value)
    value=physical(value)
    if len(clip.get('visible_roles',[]))==1 and clip.get('dialogue') and re.search(r'foreground (?:figure|shoulder)|seen from behind',value,re.I):
        return 'Stay on the registered face in the established location, looking toward the edge of the frame.'
    return value

def assess(raw,frames,clip=None):
    value=raw.get('action_evidence') if isinstance(raw,dict) else None
    rows=[value.get(k) for k in ('before','contact','after')] if isinstance(value,dict) else []
    valid=bool(rows) and all(isinstance(r,dict) and type(r.get('frame')) is int and r['frame'] in frames and
                   isinstance(r.get('observation'),str) and r['observation'].strip() for r in rows)
    if valid:
        valid=rows[0]['frame']<rows[1]['frame']<rows[2]['frame'] and len({r['observation'].strip() for r in rows})==3
    # An explicitly absent event has no frame number. Require two real
    # surrounding samples and an affirmative account of the contrary state.
    if (not valid and isinstance(value,dict) and value.get('status')=='missed'
            and raw.get('status')=='observed' and all(isinstance(r,dict)
            and isinstance(r.get('observation'),str) and r['observation'].strip() for r in rows)
            and 'frame' in rows[1] and rows[1]['frame'] is None
            and all(type(r.get('frame')) is int and r['frame'] in frames for r in (rows[0],rows[2]))
            and rows[0]['frame']<rows[2]['frame'] and len({r['observation'].strip() for r in rows})==3):
        why=rows[1]['observation'].lower()
        valid=(bool(re.search(r'\b(?:remain|remains|stays?|kept|throughout|at all times|instead|never moves?|continuously)\b',why))
               and not re.search(r'uncertain|obscur|occlud|out of (?:view|frame)|cannot tell|sparse|hidden|obstruct|cut away|not sampled|unclear',why))
        if not valid and contact_view(clip or {})=='stride':
            narrative=' '.join(r['observation'] for r in rows)
            valid=bool(re.search(r'\bacross all sampled\b',why)
                       and re.search(r'\b(?:no|never)\b.{0,40}\b(?:stride|step)\b',why)
                       and re.search(r'\b(?:not .{0,25}ahead|never observed)\b',narrative,re.I)
                       and not re.search(r'uncertain|obscur|occlud|out of (?:view|frame)|cannot tell|sparse|hidden|obstruct|cut away|not sampled|unclear|cropped|not visible',narrative,re.I))
    state=value.get('status') if valid and raw.get('status')=='observed' else 'unknown'
    if state=='observed' and clip and target(clip):
        # Negative or uncertain evidence cannot certify the requested action.
        if any(re.search(r'\b(?:cannot (?:tell|confirm|determine)|not (?:visible|discernible|shown)|outside the frame|fully occluded|out of frame|unclear whether)\b|无法确认|看不清|不可见',r['observation'],re.I) for r in rows):
            state='unknown'
        if exchanges(clip) and re.search(r'\b(?:still offering|never releases?|remains? with the giver|does not (?:let go|receive|release|take))\b|仍未接过|未松手',rows[-1]['observation'],re.I):
            state='unknown'
    if state=='observed' and walking_insert(clip or {}) is not None and not grounded_insert(rows[1]['observation']):
        state='unknown'
    if state=='observed' and contact_view(clip or {})=='shadow':
        events=raw.get('observed_events') or []
        words=[r.get('observation') for r in events if isinstance(r,dict)] if isinstance(events,list) else []
        # The same observer must not both stop short and certify contact from that view.
        if any(re.search(r'\b(?:stopp?ing|stops?|halt\w*|rests?|remains?)\b[^.;]{0,36}\b(?:near|short of|beside|just outside|next to)\b[^.;]{0,35}\bshadow\b',str(t),re.I)
               and not re.search(r'\b(?:then|before)\b[^.;]{0,45}\b(?:cross|overlap|cover|land|plant|step)\w*\b',str(t),re.I)
               for t in words+[rows[1]['observation']]):
            state='unknown'
    if state not in ('observed','missed'):state='unknown'
    trace=dict(status=state,samples=rows if valid else [],basis='sampled_visual_report')
    if state=='observed':return trace,[]
    issue=dict(id='visual:action_contact',state='open',category='action_progression',
               severity='major' if state=='missed' else 'uncertain',
               kind='observed_content_defect' if state=='missed' else 'review_uncertain',
               observation=' / '.join(r['observation'] for r in rows) if valid else 'Missing ordered visual evidence of the action and consequence.')
    if valid:issue['time_s']=[rows[0]['frame']/24,rows[-1]['frame']/24]
    return trace,[issue]

def visible_performance(value):
    return re.sub(r'\bpresses (?:her|his|their) lips together holding back a laugh\b',
                  'suppresses a laugh with a playful look',value,flags=re.I)

def no_extra_faces(before,spec):
    for role,name in (before.get('screen_names') or {}).items():
        if role in (before.get('visible_roles') or []) or not name:continue
        if any(re.search(r'\b'+re.escape(name)+r'\s+(?:faces (?:her|him|them) in focus|is in focus|stands|leans|walks|steps|is visible|appears in frame)\b',spec.get(k,''),re.I)
               for k in ('opening','action','closing')):
            return False
    return True



def near_stop(clip):
    # Use only an explicit pairwise near miss ending in a stop.
    key=clip.get('key_action')
    if (not isinstance(key,dict) or not clip.get('director_beats') or clip.get('dialogue')
        or clip.get('camera_contract') or len(clip.get('visible_roles',[]))!=2
        or not all(fact(key.get(k)) for k in ('before','contact','after'))):return False
    return bool(re.search(r'\b(?:nearly|almost|barely|just short|inches apart|narrowly|close to touching|within [0-9]+ ?(?:cm|inches) of touching)\b',key['contact'],re.I)
      and re.search(r'\b(?:collid\w*|shoulders?|bump\w*|bodies|chests?)\b',key['contact'],re.I)
      and re.search(r'\b(?:halt\w*|freez\w*|froze|brak\w*|jerk\w* back\w*|stop\w*|recoil\w*|stationary|stood still)\b',key['after'],re.I)
      and not re.search(r'\b(?:pass|cross|continue past)\b',key['after'],re.I))

def clear_lane(text):
    return re.sub(r'\b(centered in (?:the )?frame|at (?:the )?center of (?:the )?frame)(?=,|\.|$)',
                  'offset in the far background',text,flags=re.I)

def block_encounter(clip,rows):
    if not near_stop(clip) or len(rows) not in (1,2):return rows
    if any(set(row.get('visible_roles',[]))!=set(clip['visible_roles']) for row in rows):return rows
    rows=deepcopy(rows)
    rows[0]['opening']=clear_lane(rows[0]['opening'])
    end=rows[-1]
    if len(rows)==2:
        first=rows[0].get('action','')
        if re.search(r'\b(?:brake|recoil|rock back|freeze|stop)\w*\b',first,re.I):
            end['cut_on']='The last planted foot holds and both actors settle after braking'
            end['reveal']='Their surprised faces, still stopped at the same narrow gap with the same left and right positions'
            rows[0]['camera']='Stable full two-shot. Keep both profiles and the ground visible through the single approach and brake.'
            end['opening']='They are already stationary at close range. Match their final spacing and posture exactly.'
            end['camera']='Steady closer reaction two-shot, maintaining the axis.'
            return rows
        end['cut_on']='Both actors enter the same clear lane while still several steps apart'
        end['reveal']='Both actors close the remaining gap in the same plane, with space still visible between them'
    end['camera']='Stable oblique full two-shot, clear space between bodies, all landmarks behind the actors and off to one side.'
    return rows

def motion_constraint(clip,retry):
    camera=('Keep both profiles visible through the last stride, feet clear of the frame edges.' if retry==2 else
            'Keep both silhouettes in a clear three-quarter view.' if retry else
            'Show both profiles against a clear background.')
    return (camera+' Keep both actors in front of the background landmarks. In one uninterrupted movement, '
        'the gap shrinks to a sliver; they brake just short of touching, rock back and freeze mid-stride facing one another. '
        'Keep their original left and right order.')

def grounded_cuts(config,receipt,targets,report,findings):
    """Challenge weak claimed cuts even at the planned count. Motion cannot certify a match."""
    import subprocess
    from pathlib import Path
    marks=report.get('cuts') or []
    matched=bool(targets and marks and not findings and report.get('status')=='observed' and len(marks)==len(targets)-1)
    if (not targets or not marks or (not matched and (not findings or len(marks)<=len(targets)-1))
        or any('mismatch' in (m.get('coverage'),m.get('continuity')) for m in marks)):
        return report,findings
    try:
        count=int(receipt['frames'])
        if not 2<=count<=360:return report,findings
        if any(not 0<=m['before_frame']<m['after_frame']<count for m in marks):return report,findings
        data=subprocess.check_output([str(Path(config['media_bin'])/'ffmpeg'),'-v','error',
          '-nostdin','-threads','1','-i',receipt['path'],'-an','-frames:v',str(count),
          '-vf','scale=96:54:flags=area,format=gray','-f','rawvideo','-'],timeout=12)
        n=96*54
        if len(data)!=n*count:return report,findings
        def delta(i):
            return sum(abs(a-b) for a,b in zip(data[(i-1)*n:i*n],data[i*n:(i+1)*n]))/n
        scores=[round(max(delta(i) for i in range(m['before_frame']+1,m['after_frame']+1)),2) for m in marks]
    except (KeyError,ValueError,TypeError,OSError,subprocess.SubprocessError):
        return report,findings
    evidence=dict(reported=marks,adjacent_gray_mad=scores,scale='96x54')
    # Search one sampling interval on each side of a weak bracket. Never count
    # another mark twice or infer the roles/new angle from luminance alone.
    nearby=[]
    occupied={f for m in marks for f in range(m['before_frame']+1,m['after_frame']+1)}
    for j,(mark,score) in enumerate(zip(marks,scores)):
        if score>=8:continue
        left,right=mark['before_frame'],mark['after_frame']
        peaks=[(delta(i),i) for i in range(max(1,left-5),min(count,right+7)) if i not in occupied]
        peak,frame=max(peaks,default=(0,0))
        if peak>=20 and peak>score*4 and all(abs(frame-q['frame'])>3 for q in nearby):
            nearby.append(dict(mark=j,frame=frame,mad=round(peak,2),interpretation='timing_uncertain'))
    evidence['nearby_changes']=nearby
    if (matched and min(scores)<1.5) or (min(scores)<8 and max(scores)>=16 and min(scores)<.36*max(scores)):
        msg='A reported cut lacks full-rate visual support. Check original footage; no cut count accepted.'
        if nearby:
            msg='A strong change lies just outside the sampled interval. Inspect timing; do not infer a missing setup or certify a cut.'
        from .clip_structure import _cut_finding
        return dict(status='unknown',cuts=[],summary=msg,frame_audit=evidence),[_cut_finding(msg,'uncertain','review_uncertain')]
    return dict(report,frame_audit=evidence),findings



def current_only(raw, previous, current):
    """Strip only an unambiguous previous sequence and boundary. Never invent a cut."""
    if not previous or not current or not isinstance(raw, dict) or raw.get('status') != 'observed':
        return raw
    cuts = raw.get('cuts')
    if not isinstance(cuts, list) or not all(isinstance(c, dict) for c in cuts):
        return raw
    pairs = [(c.get('before_frame'), c.get('after_frame')) for c in cuts]
    if any(type(n) is not int for pair in pairs for n in pair):
        return raw
    boundary = (previous[-1], current[0])
    if boundary[0] <= boundary[1] or pairs.count(boundary) != 1:
        return raw
    i = pairs.index(boundary)
    nxt = dict(zip(previous, previous[1:]))
    last = -1
    for start, end in pairs[:i]:
        if nxt.get(start) != end or start < last:
            return raw
        last = end
    if i+1 == len(cuts):
        return dict(raw, cuts=[], status='unknown', summary='No independent within-clip cut evidence after the join.')
    if not isinstance(raw.get('summary'), str) or not raw['summary'].strip():
        return raw
    return dict(raw, cuts=cuts[i+1:], summary='Only the current clip is counted after separating the join.')


def repeated_motion(frames, stop, fps):
    """Test a very specific contradiction. A settled image jumps back into the same
    ordered motion and settles again. Never use pixel similarity to certify a stop."""
    step = max(1, round(fps / 4))
    if stop < 3*step or stop+5*step >= len(frames):
        return None
    def dist(i, j):
        return sum(abs(a-b) for a,b in zip(frames[i], frames[j])) / len(frames[i])
    # Require a stable hold before the first discontinuity. No search over arbitrary cycles.
    for jump in range(stop+1, len(frames)-4*step):
        if dist(jump, stop) < 7:
            continue
        if jump-stop < step or dist(jump-1, jump) < 8 or dist(jump-1,stop) > 3:
            return None
        matches = []
        for f in range(jump, len(frames), step):
            away = dist(f,stop)
            if away < 3:
                if len(matches) >= 4 and matches[-1][1]-matches[0][1] >= 2*step:
                    return dict(jump=jump, returned=f, ordered_pairs=matches, sample_step=step)
                return None
            if away < 7:
                continue
            # Require the best match, not merely a possible continuation.
            error, earlier = min((dist(f,k),k) for k in range(0,stop, max(1,step//2)))
            if error >= min(5,.55*away) or (matches and earlier <= matches[-1][1]):
                return None
            matches.append([f, earlier, round(error,2)])
        return None
    return None


def challenge_stop(config, receipt, clip, trace, findings):
    """Keep the original review and add a local contradiction for the selector."""
    import subprocess
    from pathlib import Path
    if trace.get('status') != 'observed' or not near_stop(clip):
        return trace, findings
    try:
        count, fps = int(receipt['frames']), float(receipt['fps'])
        stop = trace['samples'][-1]['frame']
        if not (2 <= count <= 360 and fps == 24 and type(stop) is int and 0 <= stop < count):
            return trace, findings
        data = subprocess.check_output([str(Path(config['media_bin'])/'ffmpeg'), '-v','error','-nostdin',
                '-threads','1','-i',receipt['path'],'-an','-frames:v',str(count),
                '-vf','scale=96:54:flags=area,format=gray','-f','rawvideo','-'],timeout=12)
        n = 96*54
        if len(data) != n*count:
            return dict(trace, recurrence_check='unavailable'), findings
        conflict = repeated_motion([data[k:k+n] for k in range(0,len(data),n)],stop,fps)
    except (IndexError,KeyError,TypeError,ValueError,OverflowError,OSError,subprocess.SubprocessError):
        return dict(trace, recurrence_check='unavailable'), findings
    if not conflict:
        return dict(trace, recurrence_check='no_recurrence_detected'), findings
    message = ('After the reported stop at frame %d the picture jumps at frame %d, repeats '
               'the earlier ordered movement and returns to the stopped pose by frame %d. '
               'Keep a single approach and hold the final spacing.') % (stop,conflict['jump'],conflict['returned'])
    issue = dict(id='visual:repeated_approach', category='action_progression', severity='major',
                 state='open', kind='observed_content_defect', observation=message,
                 time_s=[conflict['jump']/fps,conflict['returned']/fps])
    return dict(trace, status='unknown', recurrence_check=conflict), findings+[issue]
