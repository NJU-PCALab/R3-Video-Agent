"""Keep non-verbal staging separate from the literal speech track."""
import re

# A trailing reported utterance is not an independent gesture. Do not remove
# object names (a request form), subsequent movements or actual quoted lines.
GLOSS = re.compile(r"(?:,\s*(?:and\s+)?|\s+and\s+)(?:requests?|requesting|asks? for|asking for|explains?|explaining|declares?|declaring|announces?|announcing|inquires? about|insists? on)\s+(?!form\b|slip\b|letter\b|document\b|card\b)(?![^,.;!?]*\b(?:and|then|while|before|after|as)\b)[a-zA-Z][a-zA-Z' -]{0,80}(?=\s*[,.;!?]|$)",re.I)
ROOM=r"(?:studio|room|hall(?:way)?|shop|office|classroom|kitchen|lobby|corridor|street|stage|store|courtyard|platform|station|workshop|cafe|restaurant)"
def gesture(value):
    if not isinstance(value,str):return value
    # Never rewrite a literal quote, a timed block or an asset label.
    if '<d>' in value or re.search(r'["“”]',value):return value
    # An inferred pause must not compete with the voice window. Keep the listener
    # and response. Explicitly timed timelines are handled separately by the host.
    value=re.sub(r"\b\d+ (?:full )?seconds of silence pass with no verbal response from ([A-Z][A-Za-z]*(?: [A-Z][A-Za-z]*){0,2}|<Subject [0-9]+>)(?=[.;,]|$)",
                 r"\1 holds still for the reaction",value)
    # An unattributed background vocal cue attached to a crowd reaction cannot
    # add a speaker. Keep the visible action. Never strip words or named owners.
    if re.search(r'\b(?:crowd|onlookers|spectators|bystanders|villagers|passersby|audience|guests)\b',value,re.I):
        value=re.sub(r',\s*(?:muttering|murmuring|whispering|chattering|talking)(?:\s+(?:quietly|softly))?\s+(?:among themselves|to each other|to one another)\s*([.]?)$',r'\1',value,flags=re.I)
    return GLOSS.sub('',value)

def occupied(value,roles):
    """A visible action owner has priority over a generic empty-set description."""
    if not roles or not isinstance(value,str):return value
    if re.search(r'\b(?:enters?|steps? into|walks? in|before .*arrives?)\b',value,re.I):return value
    value=re.sub(r'\bempty\s+(?=(?:(?:old|photo|small|large|dark|quiet|school|sunlit)\s+){0,3}'+ROOM+r'\b)','',value,flags=re.I)
    value=re.sub(r'\b('+ROOM+r')\s+is\s+empty(?:,\s*no (?:one|people) present)?\b',r'\1 is quiet',value,flags=re.I)
    return value

def consolidate(summary,shots):
    """Only collapse identical beat text already staged on camera, never state checks."""
    def trim(m):
        return '' if re.search(r'(?<![\w.])'+re.escape(m[2].strip())+r'(?=\s|$)',shots) else m[0]
    if not ('entry_state target:' in summary or 'exit_state target:' in summary):return summary
    return re.sub(r'\b(Beat \d+|Visible result): ([^\n.]+\.)(?: |$)',trim,summary)

def simultaneous(clip,cut,rows,delayed):
    if delayed or len(rows)!=1 or len(clip.get('dialogue') or [])!=1:return False
    tm=clip.get('production_timing') or {}
    return (tm.get('speech_over_action') is True and not clip.get('dialogue_timeline')
            and not clip.get('camera_contract') and rows[0].get('visibility')=='on_screen'
            and clip['seconds']-rows[0]['end_s']>=4 and cut.get('speech_lines')==[1])
