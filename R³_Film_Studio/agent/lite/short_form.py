"""Pacing checks on story time, never on generator take count."""
import re

WRITE = """
Write the short as a chain of attempts, not a narrated synopsis. Begin on the
irreversible act with an immediate challenge and a counter, while hands are
still busy. For each scene, let the last discovery FORCE the next choice.
Give the other character leverage and a plausible reason to withhold the truth.
A joke should expose something. A callback changes meaning at the end.
Budget real speaking time (~4.8 Mandarin characters per second). In this
dialogue-led short, aim for roughly half to two thirds of screen time in
natural speech. Spend the rest on actions that change the situation. Treat
this as a rehearsal aid, not a word quota. Keep short unequal turns, room
for the listener, and one earned pause at the change of mind. Never repeat
a point to fill a clock. Do not turn an action, pause or laugh into dialogue.
If the first question or last answer is short, pair it with its immediate
reply or physical result. Do not assign a whole scene to two brief lines.
Preserve locked occurrences and secrets. Do not add new speakers.
"""
BOARD = """
Design each clip as a short exchange or a distinct irreversible event.
If a question and a short answer fit, keep both in one clip with both
speakers visible in the plan. Prefer acting DURING words when possible.
Only budget action separately if speech must actually wait. An insert
should prove a new fact and return to its witness. A door, a glance and
a hand landing are often parts of a single beat. Avoid padding each with
another hold. Never slow the physical speed to fill time. Split a long
exchange on a changed intention, not mid-sentence. Leave room for native
voice timing; avoid cramming several long speeches into one clip.
"""
LOCAL = """
Direct the change in advantage. Use the shot that first shows the new
information. For alternating speakers give the rejoinder its own angle
when it changes the power balance. Cut on a hand blocking the action,
an object turning over, a listener catching a lie or a shift in gaze.
Neither restage the same beat nor add empty reaction coverage. If the
exchange depends on uninterrupted contact, keep both subjects readable.
Never insert slow motion or slow push-ins as a substitute for action.
"""

def active(source, config):
    from .pace_policy import dialogue_short
    return dialogue_short(source, config)

def check(script, target):
    from .production_board import line_seconds, scene_budgets
    scenes=script.get('scenes') or []
    if not scenes:return {}
    prices=scene_budgets(scenes,target,{})
    out=[]; total=0
    for i,(s,frames) in enumerate(zip(scenes,prices),1):
        lines=s.get('dialogue') or []
        times=[line_seconds(u) for u in lines]
        duration=frames/24
        total+=sum(times)
        if not lines:continue
        ratio=sum(times)/max(duration,.01)
        reason=('too little room to deliver and react' if ratio>.8 else
                'short exchange stretched across scene' if ratio<.30 and duration>=14 else
                'split monologue at a consequential interruption' if max(times)>9 else None)
        if reason:out.append(dict(scene=i,screen_s=round(duration,2),voice_s=round(sum(times),2),issue=reason))
    return dict(dialogue_fraction=round(total/max(target,1),3),inspect=out,
                rewrite=bool(total and (total<.39*target or total>.78*target or len(out)>=2)),
                guidance='Correct slack by developing an obstacle, inference or reply, or re-budget the scene. Preserve earned silence, not padded speech.')

def lead(rows):
    from .clip_structure import frame_ranges
    n=0
    for c in rows:
        frames=round(24*c.get('seconds',0)) or (c.get('production_timing') or {}).get('planned_frames') or 0
        if c.get('dialogue'):
            timeline=c.get('dialogue_timeline') or []
            if timeline and isinstance(timeline[0],dict) and type(timeline[0].get('start_s')) in (float,int):
                return n+round(timeline[0]['start_s']*24)
            cuts=c.get('camera_segments') or []
            if cuts and all(isinstance(x,dict) and type(x.get('weight')) in (float,int) and x['weight']>0 and type(x.get('minimum_frames',0)) is int for x in cuts):
                try:
                    for cut,(start,_) in zip(cuts,frame_ranges(cuts,frames/24)):
                        if cut.get('speech_lines'):return n+start+5
                except ValueError:pass
            return n
        n+=frames
    return None

def risk(rows,opening=False):
    from .production_board import line_seconds
    risks=[];silent=0
    for i,c in enumerate(rows,1):
        duration=c.get('seconds',0)
        lines=c.get('dialogue') or []
        speech=sum(line_seconds(u) for u in lines if isinstance(u,dict) and isinstance(u.get('text'),str))
        physical=len(c.get('director_beats') or c.get('action_beats') or [])
        silent=(silent+duration) if not lines else 0
        if silent>6 and physical<2 and not c.get('camera_contract'):
            risks.append((i,'long silent setup',round(silent-6,2)))
        elif lines and physical<2 and duration-speech>4.5 and speech<duration*.43:
            risks.append((i,'brief line with long tail',round(duration-speech-4.5,2)))
    if opening:
        at=lead(rows)
        if at is None or at>96:risks.append((1,'late first exchange',round((at or 480)/24-4,2)))
    return risks

def price(doc,opening):
    risks=risk(doc['clips'],opening)
    return (any('late first' in p for _,p,_ in risks),sum(w for _,_,w in risks))

def opening_weights(clip,cuts):
    """Move only discretionary time off an opening insert. Never move words or drop a setup."""
    from .clip_structure import frame_ranges
    if not cuts or not clip.get('dialogue') or clip.get('dialogue_timeline') or clip.get('camera_contract'):return cuts
    if not all(isinstance(x.get('speech_lines'),list) for x in cuts):return cuts
    j=next((j for j,x in enumerate(cuts) if x['speech_lines']),0)
    if j==0:return cuts
    original=frame_ranges(cuts,clip['seconds'])
    if original[j][0]<=91:return cuts
    peak=max(x['weight'] for x in cuts[j:])
    updated=[dict(row,weight=.1 if i<j else min(1000,max(.1,100*row['weight']/peak))) for i,row in enumerate(cuts)]
    return updated if frame_ranges(updated,clip['seconds'])[j][0]<original[j][0] else cuts

def child_timing(child,parent,last):
    """Recompute child-local timing. Preserve parent facts only in the split receipt."""
    from .production_board import line_seconds
    lines=child['dialogue']
    frames=round(24*child['seconds'])
    estimate=sum(line_seconds(u) for u in lines)+.18*max(0,len(lines)-1)
    child.pop('music_cue',None)
    if last and parent.get('music_cue') in ('transition','climax'):
        child['music_cue']=parent['music_cue']
    if parent.get('production_timing'):
        child['production_timing']=dict(planned_frames=frames,estimated_dialogue_seconds=round(estimate,3),
            fps=24,cut_reason='Continue the same event at a complete turn boundary',timing_origin='voice_partition')
        child.pop('timing',None)
    if not parent.get('director_beats'):return
    from copy import deepcopy
    if last:
        beats=deepcopy(parent['director_beats'])
        for beat in beats:
            if re.fullmatch(r"[\w -]{1,32} (?:speaks?|delivers?) (?:her|his|their|the) (?:assigned )?line(?: recounting [\w -]{1,90})?[.!]?",beat['result'],re.I):
                beat['result']='The visible gesture settles in its new position.'
    else:
        child.pop('key_action',None)
        beats=[dict(action='Preserve the current physical arrangement. Let the visible reaction develop in real time.',
                    result='The initial positions remain clear.')]
    child['director_beats']=beats
    moves=[dict(action=b['action'],visible_result=b['result']) for b in beats]
    spec=child['render_spec']
    if not last:
        child['exit_state']=beats[-1]['result']
    if child['completion_split']['part']>1:
        child['entry_state']=spec['opening']='Continue the preceding gaze and physical positions in the same uninterrupted event.'
    spec['action']=' '.join(b['action'] for b in beats)
    spec['closing']=beats[-1]['result']
    child['action']=spec['action']
    child['action_beats']=moves
    child['shot_design'].update(opening=spec['opening'],closing=spec['closing'],carry_state=child['entry_state'])
    child['microshots'][0]['action']=child['action']
