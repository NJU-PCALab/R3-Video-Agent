"""Cast closure at storyboard admission and cue hygiene at camera handoff."""
import re

GUIDE = """
Declare every foreground participant in visible_roles, including listeners, hands and shoulders.
A person named only as a gaze target stays outside frame. For a solo setup use a clean single
instead of a second person's shoulder or reflection. Do not invent a reverse angle on a new actor.
Carry visible wardrobe, face and blocking across cuts. Use physical actions only in all beat,
result, cut and state fields. Never summarize, translate or narrate a character's words in English.
The original timed lines alone control speech. Prefer a single spatial field to split screens.
"""

def framed_reaction(row,alias):
    """Require independent in-frame evidence and an authored reaction.
    A gaze target, a mentioned hand or a voice alone is not a visible participant.
    """
    spec=row.get('render_spec') or {}
    opening=spec.get('opening')
    if not isinstance(opening,str) or not isinstance(alias,str) or not alias.strip():
        return False
    reaction=[spec.get('closing','')]
    reaction.extend(b.get('result') for b in row.get('director_beats',[]) if isinstance(b,dict))
    reaction=[t for t in reaction if isinstance(t,str)]
    # An explanation of the reaction is not a spatial instruction.
    # Test negation and framing on the physical clause, not reported content.
    reaction=[re.split(r',\s*(?:ready|about) to (?:admit|confess|explain)\b',t,1,flags=re.I)[0] for t in reaction]
    text=' '.join([opening,*reaction])
    if re.search(r'["“”<>\[\]]|\b(?:off[- ]?(?:screen|camera|frame)|outside (?:the )?frame|out of frame|unseen|absent|hidden|invisible|never|not|no|reflection|portrait|photograph|memory|imagines?|flashback)\b',text,re.I):
        return False
    name=re.escape(alias)
    limb=r"\b"+name+r"['’]s\s+(?:(?:right|left)\s+)?(?:hands?|fingers?|wrist|arm|face|eyes|shoulder)\b"
    edge=r"\b(?:in (?:the )?frame|in (?:the )?foreground|at (?:the )?(?:bottom|top|edge|left|right) of (?:the )?frame|at (?:the )?frame edge)\b"
    if not re.search(limb+r'[^,.;]{0,82}'+edge,opening,re.I):
        return False
    action=r"(?:^|[.;]\s+)(?:Then\s+)?"+name+r"(?:\s+(?:slumps|recoils|flinches|blinks|freezes|winces|staggers)|['’]s\s+(?:shoulders (?:drop|slump)|head (?:drops|bows)|eyes (?:widen|close)))\b"
    return any(re.search(action,t,re.I) for t in reaction)


def admit_actors(row, stages, cast, blocked):
    """Repair unequivocal active subjects before allocating portraits, never guess stages."""
    who = row['visible_roles']
    if (row.get('screen_state') or {}).get('absent'):
        return
    if row.get('camera_segments') or (row.get('camera_contract') or {}).get('action_type') in ('single_mechanism','endpoint_staging'):
        return
    spec = row.get('render_spec') or {}
    cues = [spec.get(k,'') for k in ('opening','action','closing')]
    cues += [b.get('action','') for b in row.get('director_beats',[]) if isinstance(b,dict)]
    for role, alias in (row.get('screen_names') or {}).items():
        if role in who or role not in cast or role in (row.get('offscreen_voice_only_roles') or []):
            continue
        if len(stages.get(role,[])) != 1 or cast[role]['image_asset_id'] in blocked:
            continue
        pattern = r'(?:^|[.;]\s+)(?:Then\s+)?'+re.escape(alias)+r'\s+(?:faces (?:her|him|them) in focus|is in focus|stands|sits|hands|releases|slides|walks|steps|grabs|pushes|pulls|reaches|takes|nods|turns|lifts|holds|passes|catches|leans)\b'
        explicit = (row.get('director_beats') and not row.get('camera_contract') and
                    alias and list(row.get('screen_names',{}).values()).count(alias)==1 and
                    not any(v.get('speaker')==role and v.get('on_screen_or_offscreen')=='off_screen'
                            for v in row.get('dialogue') or () if isinstance(v,dict)) and
                    framed_reaction(row,alias))
        if explicit or any(isinstance(c,str) and re.search(pattern,c,re.I) and not re.search(r'off[- ]?(?:screen|camera|frame)|outside (?:the )?frame|out of frame',c,re.I) for c in cues):
            who.append(role)
            if isinstance(row.get('character_states'),dict):
                row['character_states'].setdefault(role,{'stage':stages[role][0]})

def physical(text):
    # Only English direction fields. Never process literal dialogue or reference labels.
    text = re.sub(r'\b(?:has\s+)?(?:admits?|admitted|confesses|confessed|explains?|explained|verbally (?:rejects?|denies|refuses?))\s+(?!light\b|sunlight\b|air\b|visitors\b|guests\b)(?:that\s+|he\s+|she\s+|they\s+|the truth\b|his guilt\b|her guilt\b|the [^.;\n]*?out loud\b)[^.;\n]*',
                  'holds a tense expression', text, flags=re.I)
    return re.sub(r'\b(?:delivering|making) (?:a|his|her|their) confession\b(?! (?:letter|note))','looking uneasy',text,flags=re.I)

_CONTACT = r"(?:taps|touches|presses|pats|pokes)"
_PART = r"(?:finger|fingertip|index finger|thumb|hand|wrist)"

def insert_contacts(clip, names):
    # Resolve only sequential off-frame contacts in an object insert.
    if clip.get('visible_roles') or clip.get('camera_segments'):
        return ()
    spec = clip.get('render_spec') or {}
    if not re.search(r'\b(?:insert|macro|close[- ]?up|tight frame)\b',
                     ' '.join(str(spec.get(k) or '') for k in ('camera','opening')), re.I):
        return ()
    aliases = [v for v in (names or {}).values() if isinstance(v,str) and v.strip()]
    if len(aliases)<2 or len(set(aliases))!=len(aliases):
        return ()
    token = r'(?<!\w)(' + '|'.join(map(re.escape, sorted(aliases,key=len,reverse=True))) + r')(?!\w)'
    action = spec.get('action') or ''
    subjects = list(re.finditer(token+r"(?:['’]s\s+"+_PART+r")?\s+"+_CONTACT+r"\b", action))
    if len(subjects)!=2 or len(re.findall(token,action))!=2:
        return ()
    first, second = subjects
    if first[1]==second[1] or not re.search(r'\bthen\b',action[first.end():second.start()],re.I):
        return ()
    if re.search(r'\b(?:together|simultaneously|twice|repeatedly|times|while|without|never|not|before|left|right)\b', action, re.I):
        return ()
    return first[1],second[1]

def stage_body(text, names, visible, *, contacts=()):
    def clean(direction):
        direction = physical(direction)
        for role,alias in (names or {}).items():
            if role in visible or not alias:
                continue
            name = r'(?<!\w)'+re.escape(alias)+r'(?!\w)'
            if not visible and alias in contacts:
                tag = ("the first participant's ", "the second participant's ")[contacts.index(alias)]
                direction = re.sub(name + r"(?:['’]s)?\s+("+_PART+r")\b", lambda m: tag+m[1], direction)
                direction = re.sub(name + r"(?=\s+"+_CONTACT+r"\b)", lambda m: tag+'hand', direction)
            # Solo clips sometimes retain a cropped listener from the preceding setup.
            # Remove only a separate visibility clause for an unbound alias, preserving
            # gaze targets, the next subject, label tokens and protected dialogue.
            if len(visible) == 1:
                direction = re.sub(
                    r'(^|[,;.]\s+|\n)' + name +
                    r'\s+(?:(?:is|remains|stays|appears)\s+)?(?:(?:partially|partly|barely|still|fully)\s+){0,2}'
                    r'visible\b[^,.;\n<>]*',
                    r'\1keep the far side outside frame', direction)
            # Old plans and replans cannot grow a cast at dispatch. An off-camera
            # actor must not be given a second visible action in a solo frame.
            direction = re.sub(name+r'\s+(?:stands|sits|hands|releases|slides|walks|steps|grabs|pushes|pulls|reaches|takes|nods|turns|lifts|holds|passes|catches|leans)\b[^.;\n<>]*',
                               'Keep the far side outside frame',direction)
            direction = re.sub(r'(?i)\b(?:towards?|past|behind|at|across from)\s+'+name+r"(?!['’]s)",'toward the edge of frame',direction)
            direction = re.sub(name+r"(?:['’]s)?", 'the offscreen counterpart', direction)
        if len(visible)==1:
            direction=re.sub(r'\bover[ -]the[ -]shoulder\b','clean single',direction,flags=re.I)
        return direction
    return ''.join(piece if i%2 else clean(piece)
                   for i,piece in enumerate(re.split(r'(<d>.*?</d>|<(?:Subject|Picture|Audio) [0-9]+>)',text,flags=re.S)))
