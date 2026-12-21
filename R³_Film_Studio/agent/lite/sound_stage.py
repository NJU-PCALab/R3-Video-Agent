"""Film sound and opening coverage. No model calls, music assets, or mixing."""
import re

WRITER = """
For a dialogue-led short, begin in the middle of a consequential action. Let a
character challenge or confess while acting. Put a meaningful, short exchange in
the opening few seconds. Do not spend two shots on entry and placement before
the confrontation. Respect deliberate silent openings, reveals, and locked lines.
Make each reply change a decision. Use the time saved for a cause or counteroffer.
"""
BOARD = """
Time the opening from frame zero. Unless an intentional silent lead is required,
put the first existing line in the first clip; if a necessary insert comes first,
limit it to 4 seconds. Place the opening sound, object and listener in a single
playable beat. Do not invent dialogue or advance a secret to achieve this.
For short lines, avoid padding a visible speaker with a long idle tail.
Move to a listening face, a consequence, or a material detail after the words.
Do not pad the action budget. Keep a separate scene-wide clock.
"""
COVERAGE = """
For a brief line followed by a long reaction, let the lens leave the speaker
on the last completed word for a motivated silent reaction or an object already
in the beat. Keep all original line indices on the actor's setup. The new setup
has speech_lines=[] and a concrete physical change. If the process must remain
continuous keep it unbroken. On wordless actions avoid a conversational face-off:
frame working hands, the changed object and readable eye lines.
"""
SCORE = """
Only for an earned emotional climax or a genuine scene transition, optionally
nominate one clip in this scene with music_cue equal to 'climax' or 'transition'.
Omit this field otherwise. The host selects a few isolated instrumental H3 cues;
use no music assets, song, humming, voice-over or post score. Keep all audio
directions outside visual fields. Preserve story-critical ambient sounds.
"""
OBSERVE = """
Listen past the last intended word through the very last frame. Transcribe
every distinct extra syllable, foreign phrase or repetition with its interval.
Report intelligibility and vocal source independently of whether it fits the story.
Do not treat incidental foley as speech. An optional instrumental cue is permitted
only if sound_policy authorizes it. Absence is fine. Flag unintended vocals,
style drift, audible cutoff, dialogue masking or a cue outside the permitted window.
"""
SILENT = 'No intelligible speech. Only location sounds, physical foley and the specified instrumental cue.'
TIMED = 'Use the listed voices only during their timed dialogue windows. Outside them allow only location sound, physical foley and the specified instrumental cue.'
STYLE = {'period':'soft plucked guqin with a faint bamboo flute, pentatonic D, slow 68 bpm',
         'modern':'soft felt piano with restrained bowed strings, D minor, slow 68 bpm'}
def mode(config):
    value=config.get('native_score')
    return value if isinstance(value,str) and value in STYLE and not config.get('post_score') and (
        config.get('editing_policy') or {}).get('background_music')=='none' else None

def fast_open(source):
    if re.search(r'(开场|开头|片头|首段|前.{0,5}秒).{0,18}(无对白|无台词|默片|静默|不说话|无声|沉默|秒)|慢节奏|长镜头开场|无对白短片|silent opening|wordless|slow burn|no dialogue',source,re.I):
        return False
    return bool(re.search(r'开场直接|开头直接|当场认|开门见山|快节奏|快问快答|紧凑|in medias res|cold open',source,re.I))

def lead(rows):
    from .short_form import lead as timed_lead
    return timed_lead(rows)

def opening_cost(doc):
    n=lead(doc.get('clips',[]))
    return max(0,n-96) if n is not None else 10**6

def assign(rows, config):
    # Never trust a free-form score, cue time or arbitrary extra sound reference.
    enabled=mode(config)
    last=-5;used=0;scenes=set()
    for i,c in enumerate(rows):
        cue=c.pop('music_cue',None)
        if not enabled or cue not in ('climax','transition') or not i or i-last<3:continue
        scene=c.get('scene_id') or c.get('scene')
        if not isinstance(scene,str) or scene in scenes or not scene:continue
        if cue=='transition' and not any(j in range(len(rows)) and
            (rows[j].get('scene_id') or rows[j].get('scene')) not in (None,scene) for j in (i-1,i+1)):continue
        if c.get('camera_contract') or c.get('nonverbal_events') or c.get('music_asset_id'):continue
        # Reserve space for the cue before counting it against the film budget.
        timing=c.get('production_timing') or {}
        if c.get('dialogue') and c.get('seconds',0)-(timing.get('estimated_dialogue_seconds') or 0)<2.8:continue
        if used>=max(1,round((config.get('target_seconds') or 180)/85)):continue
        c['music_cue']=cue
        scenes.add(scene);last=i;used+=1

def cue(clip,config,plan,bindings):
    style=mode(config)
    kind=clip.get('music_cue')
    if not style or kind not in ('transition','climax') or not clip.get('director_beats'):return
    if clip.get('camera_contract') or clip.get('nonverbal_events') or clip.get('music_asset_id'):return
    retry=plan.get('coverage_retry') or {}
    if any(retry.get(k) for k in ('repair_music','repair_ambience','repair_silent_track','stop_extra_speech')):return
    end=round(clip['seconds']-.35,2)
    start=round(max(.3,end-4, (bindings[-1]['end_s']+.25) if bindings else .3),2)
    if end-start<1.8:
        if not (config.get('studio_sound_design') and kind=='climax' and end>=4.5 and bindings):
            return
        # One brief, ducked tail underneath a climax. No dialogue is moved.
        start=round(max(.5,end-3.2),2)
        return dict(kind=kind,style=style,start=start,end=end,duck=True)
    return dict(kind=kind,style=style,start=start,end=end)

def instruction(c):
    return (f"One very soft instrumental {c['kind']} cue from {c['start']}s to {c['end']}s. "
            f"Use the same recurring three-note falling motif: {STYLE[c['style']]}. "
            "Gently fade in and fully fade out within this interval. Keep foley clear. No vocals."
            + (" Duck well below every syllable, with a small lift only in the gap after speech." if c.get("duck") else ""))

def context(candidate, config):
    c=(candidate.get('binding_contract') or {}).get('native_cue')
    if not c:return {'background_music':(config.get('editing_policy') or {}).get('background_music')}
    return {'background_music':'optional_native_instrumental','permitted':instruction(c)}

def sound_note(clip,rows,plan):
    if not clip.get('director_beats') or not rows or clip.get('nonverbal_events'):return ''
    end=rows[-1]['end_s'];tail=clip['seconds']-end
    if tail<1.5:return ''
    if (plan.get('coverage_retry') or {}).get('stop_extra_speech') and (plan['coverage_retry'].get('take') or 0)>=3:
        return f' The last word resolves at {end:g}s. The remainder is a continuous location recording with only the established physical effects.'
    return (f" The last spoken line ends at {end:g}s. From {end:g}s to the final frame "
            "keep the vocal channel empty, with uninterrupted room ambience underneath.")

def defects(candidate):
    issues=(candidate.get('quality') or {}).get('unresolved_findings',[])
    return sorted({f['category'] for f in issues if isinstance(f,dict)
        and f.get('category') in ('unexpected_speech','dialogue_fidelity','spoken_language','voice_identity','speaker_binding','source_binding','speech_completeness','sentence_ending','lip_sync')
        and f.get('state','open')=='open' and f.get('severity') in ('major','critical')})

def flags(rows):
    return [dict(position=i,clip=x['clip']['id'],take=x['take'],audio_findings=defects(x))
            for i,x in enumerate(rows,1) if defects(x)]


def stage_state(text):
    """Retain physical state, omit editorial recap of a line outside <d> tags."""
    if not isinstance(text,str):return text
    text=re.sub(r',?\s+(?:leading|transitioning) into the next scene[.!]?$','.',text,flags=re.I)
    # Remove discrete clauses only. A subject shared with a physical verb must survive.
    parts=re.split(r'(?<=[.?!])\s+|,\s+(?=(?:<Subject \d+>|[A-Z]\w+|[\u4e00-\u9fff]{1,8})[ \t])',text)
    screen=[]
    for p in parts:
        if re.fullmatch(r"(?:<Subject \d+>|[\w -]{1,32}) (?:has (?:just )?finished (?:(?:recounting|recalling) (?:the |an? )?[\w -]{1,32}|(?:his|her|the|their) (?:\w+ ){0,2}(?:line|reply|question))|is about to (?:tease|ask|answer|reply to) (?:him|her|them))[.?!]?",p,re.I):
            continue
        screen.append(p)
    return '. '.join(p.rstrip('. ') for p in screen).strip() if len(parts)!=len(screen) else text
