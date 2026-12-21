"""Audience-facing continuity at writing, scheduling, photography and review."""
import re

WRITING = """
Read the first three clips as a viewer with no scene headings. Prefer chronological action
unless a time jump is requested or changes the meaning. At a time jump plant a specific
visible or audible hinge on both sides AND a clear change of time/place, scripted into action
or spoken words. Never assume headings or lighting alone explain a flashback. Let viewers
learn a game's rule before its consequence. Make the first reply immediate in a brisk exchange.
Budget for things that actually happen. Let questions, evasions and discoveries change the next
action. Do not price a glance or one short reply as a ten-second scene. Protect intentional silence.
"""
BOARD = """
Use audience_bridge to stage the first frame and the first sound in existing English fields.
Previous action is context only. Start from its result. On a jump, show the cue before the new
consequence. For rapid exchanges keep adjacent short turns together if they fit, letting the
listener react during the line. Give each reply a separate beat and line ID, not automatically a
new clip. No hold for unused seconds. Put the next real action there instead. Attach each visible
wearable to its wearer in asset_requirements and physical action, differentiating similar bags by
color and strap count. Right/left on a person's body is anatomical, not screen direction.
"""
SHOOT = """
Use preceding_cut only as continuity evidence, not as another event to stage. Start on the
approved incoming state. Make a new place legible before a close detail. Protect line order
and the handoff between speakers. Keep each worn prop with its named wearer. For contact show the approach,
point of impact and result. Follow the specified object of contact precisely.
"""
JUDGE = """
Decide whether the first setup follows from the previous observed ending without access to
scene titles. Check that a time jump is perceptible, an action hits its intended target, and a
short reply has no long unmotivated wait. Compare each wearable against its individual owner.
When observed errors matter, cite times and ask for a specific correction within the existing
budget. Do not penalize a deliberate ellipse or a motivated pause. Missing evidence is unknown.
"""
OBSERVE = """
In observed events mark the first and last meaningful action or sound and any static gaps,
with times. If both sides of a cut are shown, report what connects them or signals a change of
place/time. Describe each visible wearer's clothing, strap type and bag color separately.
Distinguish contact with an object from contact with its shadow. Do not infer unseen actions.
"""

def bridge(previous, scene):
    before = str((previous or {}).get("title") or "")
    after = str(scene.get("title") or "")
    def clock(title):
        match = re.search(r'倒叙|回忆|闪回|过去|当下|现在|[零一二两三四五六七八九十百\d]+(?:分钟|小时|天|年|秒)[前后]|flashback|present day|earlier|later',title,re.I)
        return match.group().lower() if match else ''
    a,b = clock(before),clock(after)
    jump = bool(previous and a != b and (a or b))
    return {"from":before, "to":after, "possible_time_change":jump,
            "task":("If time changes, match an action or sound and show what changed before the next event."
                    if jump else "Orient by a shared landmark, sound, or continuing action. Respect the source timeline.")}

def brisk(source):
    from .sound_stage import fast_open
    return (fast_open(source or '') or bool(re.search(r'抢答|快节奏|节奏[紧快]|紧凑|快问快答|rapid.fire|brisk exchange',source or '',re.I))) and not re.search(
        r'长时间|刻意停顿|静默|长久|留白为主|慢节奏|[零一二两三四五六七八九十百\d]+秒(?:钟)?(?:不动|静止|沉默)|long pause',source or '',re.I)

def pace(scenes, budgets, source, estimate):
    """Move excess opening time only to more speech-heavy scenes. No lost frames."""
    if len(scenes)<2 or not brisk(source) or re.search(r'开场.{0,6}秒|前\s*\d+\s*秒|opening.{0,12}seconds',source,re.I):
        return budgets
    lines=scenes[0]['dialogue']
    if not (2 <= len(lines) <= 3 and len({l.get('speaker') for l in lines})>1):
        return budgets
    seconds=sum(estimate(l) for l in lines)
    if seconds > 5 or budgets[0] <= 14*24 or not brisk(source+'\n'+str(scenes[0].get('action',''))):
        return budgets
    out=list(budgets)
    movable=min(int(out[0]*.45),out[0]-round((seconds+7)*24))
    weights=[max(0,sum(estimate(l) for l in s['dialogue'])-seconds) for s in scenes[1:]]
    total=sum(weights)
    if total<=0 or movable<=0:
        return budgets
    for i,w in enumerate(weights,1):
        delta=min(round(movable*w/total),out[i]//5,out[0]-budgets[0]+movable)
        out[i]+=delta
        out[0]-=delta
    return out

def cut_context(selected):
    if not selected:
        return {}
    previous=selected[-1]
    prior=previous.get('clip') or {}
    opinion=((previous.get('review') or {}).get('opinions') or {}).get('visual') or {}
    events=opinion.get('observed_events')
    return {"previous_id":prior.get("id"),
            "prior_wardrobe_only":worn_items(prior,{k:k for k in (prior.get("visible_roles") or [])},
                                            {},{},True),"planned_exit_only":str(prior.get("exit_state") or "")[:420],
            "observed_visual_tail":str(events[-2:])[:650] if isinstance(events,list) and events else None,
            "rule":"Previous observations are fallible. Never perpetuate a wardrobe error or repeat previous beats."}

WEARABLE = re.compile(r'\b(?:backpacks?|handbags?|bags?|satchels?|hair\s*clips?|barrettes?|scarves|scarf|hats?|jackets?|glasses|necklaces?|earrings?|watches|wristwatches|shirts?|skirts?|coats?|uniforms?|shoes?)\b',re.I)

def worn_items(clip, subjects, images, cast, silent):
    from . import dialogue_integrity
    rules=clip.get('asset_requirements') or {}
    if not isinstance(rules,dict) or not isinstance(clip.get('character_stage_bindings',{}),dict):
        return []
    out=[]
    for role,label in subjects.items():
        stage=(clip.get('character_stage_bindings') or {}).get(role) or {}
        image=images.get(role) or {}
        key=stage.get('image_asset_id') or (cast.get(role) or {}).get('image_asset_id')
        req=rules.get(image.get('id')) or rules.get(key) or {}
        items=req.get('present') if isinstance(req,dict) else None
        if not isinstance(items,list):
            continue
        for item in items:
            if (isinstance(item,str) and WEARABLE.search(item) and
                    re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ,/'()-]{1,88}",item) and
                    not re.search(r'\b(?:no|not|without|other|background|floor|beside|behind|holding)\b',item,re.I)
                    and not (silent and dialogue_integrity.silent_speech_cue(item))):
                out.append(f'{label}: {item}')
    return list(dict.fromkeys(out))


def allocate(rows, slack):
    """Water-fill optional holds. Protect speech/action minima and the exact scene total."""
    caps=[hi-lo for _,_,lo,hi,_ in rows]
    first=[min(cap,12) if len(words)==1 and spoken<=2.5 else cap
           for cap,(_,words,_,_,spoken) in zip(caps,rows)]
    extra=[0]*len(caps)
    for bins in (first,[a-b for a,b in zip(caps,first)]):
        space=sum(bins)
        if not slack or not space:
            continue
        use=min(slack,space)
        prev=cursor=0
        for i,cap in enumerate(bins):
            cursor+=cap
            cumulative=round(use*cursor/space)
            extra[i]+=cumulative-prev
            prev=cumulative
        slack-=use
    return extra
