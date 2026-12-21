"""Keep physical beats, legal camera time and framing consistent across both paths."""
from copy import deepcopy
import re

DIRECTION = re.compile(r'\b(tilt|pan)(?:s|n?ing)?(?: slowly)? (down|up|left|right)(?:wards?)?\b', re.I)
UNSAFE = re.compile(r'["“”<>\[\]\u3400-\u9fff]|\d+[:.]\d+|\b(?:seconds?|no|never|not|without)\b',re.I)


def visible(text):
    """Remove an independent line annotation only. Never rewrite literal words or an action owner."""
    if not isinstance(text,str) or UNSAFE.search(text):
        return text
    # A physical reaction after an independent clause still belongs to the original actor.
    text = re.sub(r'\bis (?:amused|surprised|startled) by (?:his|her|their|the) (?:[a-z]+ )?answer,\s+(?=(?:hits|taps|grips|pulls|turns|looks|shifts|takes|sets|lifts|steps|leans|raises|touches)\b)', '', text)
    text = re.sub(r'\bthinks of [^,.;]{1,60}, speaks with (?:proud )?excitement\b','lifts the chin with a quick smile',text)
    text = re.sub(r',\s*speaks (?:his|her|their|the) (?:line|question|reply)(?: [a-z]+ly)?(?=[,.;]|$)','',text)
    text = re.sub(r'\s+waiting for (?:his|her|their) (?:reply|answer)(?=[,.;]|$)','',text)
    text = re.sub(r',\s*speaks (?:softly|excitedly|sharply|quietly|with [a-z]+(?: [a-z]+)?)(?=[,.;]|$)','',text)
    text = re.sub(r'\s+(?:as (?:he|she|they) speaks?|and repl(?:ies|y))(?: to (?:him|her|them))?(?=[.;]|$)','',text,flags=re.I)
    text = re.sub(r"^([A-Z][A-Za-z -]{0,30}) hears [A-Z][A-Za-z -]{0,30}'s question and (?=pauses|stops|turns)",r"\1 ",text)
    text = re.sub(r'\bspeaks while holding\b','holds',text)
    return text


def stage(clip):
    if not clip.get('director_beats') or not clip.get('dialogue') or any(clip.get(k) for k in
            ('approved_setup_count','camera_segments','camera_contract','dialogue_timeline')):
        return clip
    result=deepcopy(clip)
    for beat in result['director_beats']:
        for key in ('action','result'):
            if key in beat:beat[key]=visible(beat[key])
    for key in ('action','opening','closing'):
        if key in result.get('render_spec',{}):result['render_spec'][key]=visible(result['render_spec'][key])
    if result==clip:return clip
    from .director_handoff import sentences
    beats=result['director_beats']
    if all(isinstance(b.get(k),str) for b in beats for k in ('action','result')):
        result['render_spec']['action']=sentences([p for b in beats for p in (b['action'],b['result'])][:-1])
        result['render_spec']['closing']=beats[-1]['result']
        result['action']=result['render_spec']['action']
    return result


def camera_limit(clip):
    timing=clip.get('production_timing') or {}
    base=round(24*clip['seconds'])
    if any(clip.get(k) for k in ('dialogue_timeline','camera_contract','completion_split',
                                'approved_setup_count','duration_locked','locked','camera_segments')):
        return base
    reserve=timing.get('camera_reserve_frames',0)
    if type(reserve)!=int or not 0<=reserve<=48:reserve=0
    clock=timing.get('available_frames',360) if clip.get('dialogue') else base
    if type(clock)!=int:return base
    return min(360,base+48,max(clock,base+reserve))


def allowance(agent,clip):
    """Quote exactly the available slack. fit() admits the actual debit again."""
    from . import duration_budget as db
    base=round(24*clip['seconds'])
    timing=clip.get('production_timing') or {}
    if not db.enabled(agent.config) or not getattr(getattr(agent,'s',None),'data',{}).get('plan') or any(
            clip.get(k) for k in ('dialogue_timeline','camera_contract','completion_split','approved_setup_count')):
        return base
    reserve=timing.get('camera_reserve_frames',0)
    if type(reserve)!=int or not 0<=reserve<=48:reserve=0
    if not clip.get('dialogue') and not reserve:return base
    high=camera_limit(clip)
    low=base
    while high>low:
        test=(high+low+1)//2
        if db.issues(agent.config,db.local_reservations(agent,clip,test/24),agent.s.data['selected']):
            high=test-1
        else:low=test
    return low


def lens(source,current):
    """A directed reveal needs an axis, not a generic tilt. Never copy speech into optics."""
    axis=DIRECTION.search(source or '')
    if not axis:return current
    movement=' '.join(axis.groups()).lower()
    if re.search(r'\b(?:static|locked|tracking|handheld|tilt|pan|push in|pull back|rack focus)\b', current,re.I):
        return re.sub(r'\b(?:static|locked|tracking|handheld|tilt|pan|push in|pull back|rack focus)(?: (?:up|down|left|right))?\b',movement,current,flags=re.I)
    return current.rstrip(' .')+', '+movement+'.'


def preserve_direction(clip,rows):
    if len(rows)!=1:return
    camera=clip.get('render_spec',{}).get('camera','')
    rows[0]['camera']=lens(camera,rows[0]['camera'])


def prop_pairs(text):
    pairs={}
    for found in re.finditer(r'\b(open|unfolded|spread|closed|shut|folded)\s+(?:[a-z-]+\s+){0,4}?(fan|umbrella|book|box|letter|envelope|door|window|case|lid|notebook|bag)\b',text,re.I):
        state,noun=found.groups()
        pairs.setdefault(noun.lower(),set()).add('open' if state.lower() in ('open','unfolded','spread') else 'closed')
    return {k:next(iter(v)) for k,v in pairs.items() if len(v)==1}


def state_conflict(clip,facts):
    spec=clip.get('render_spec') or {}
    # Inspect only the initial state. A legitimate open -> closed transition is not a conflict.
    opening=spec.get('opening','')
    target=prop_pairs(opening)
    if not target:
        target=prop_pairs(str(clip.get('entry_state','')))
    if not target:
        target=prop_pairs(spec.get('action',''))
    for part in facts.get('holding') or []:
        if re.search(r'\b(?:unclear|no|not|without)\b',part,re.I):continue
        for noun,seen in prop_pairs(part).items():
            if noun in target and target[noun]!=seen:return noun,target[noun]
    return None


def align_reference(agent,ref,rule,root,clip,plan):
    from . import production_assets as pa
    from .storage import read,sha,Pending
    record=ref.get('production_asset_state')
    if not record:return ref
    original=read(record)
    conflict=state_conflict(clip,original.get('facts') or {})
    if not conflict:return ref
    noun,expected=conflict
    from .asset_fallback import enabled
    def mismatch(message):
        if enabled(agent.config):
            return pa.RejectedStateImage(message,Path(record))
        return Pending(message,status='needs_asset_repair')
    from pathlib import Path
    # Sibling states may only differ in their holding specification.
    if not rule.get('holding') or len(rule['holding'])!=1:
        raise mismatch('Unresolved physical constraint on '+ref['id'])
    for path in sorted((root/'bindings').glob('*/manifest.json')):
        sibling=read(path)
        if not sibling or not sibling.get('accepted') or sibling.get('asset_id')!=ref['id'] or sibling.get('version')!=pa.VERSION:continue
        if not sibling.get('source_sha256') or sibling['source_sha256']!=original.get('source_sha256'):continue
        if {k:v for k,v in sibling['rule'].items() if k!='holding'}!={k:v for k,v in rule.items() if k!='holding'}:continue
        if any(noun not in t.lower() for t in rule.get('holding',[])):continue
        canonical=lambda x:re.sub(r'\b(open|closed|folded|shut|unfolded|spread)\s+','',x.strip().lower())
        held=sibling['rule'].get('holding') or []
        if len(held)!=1 or canonical(held[0])!=canonical(rule['holding'][0]):continue
        facts=sibling['facts']
        if prop_pairs(' '.join(facts.get('holding',[]))).get(noun)!=expected:continue
        selected=sibling['selected']
        if sha(selected['path'])!=selected['sha256']:raise Pending('State view changed',status='needs_asset_repair')
        agent.s.event('compatible_prop_state',asset=ref['id'],expected=expected,prop=noun,selected=selected['sha256'])
        return pa._with_state(ref,selected,ref,facts,path)
    raise mismatch('Conflicting held prop state: '+ref['id']+' needs '+expected+' '+noun)


def screen_map(clip,source):
    """A compass bearing cannot mean both left and right on one camera axis.
    Prefer explicit screen blocking over a speculative cardinal annotation.
    """
    if not clip.get('director_beats') or any(clip.get(k) for k in
           ('camera_contract','approved_setup_count','camera_segments','dialogue_timeline','locked')):
        return clip
    fields=[(b,k) for b in clip['director_beats'] for k in ('action','result')]
    text=' '.join(b[k] for b,k in fields)
    axes=re.compile(r'\b(east|west|north|south) \((left|right) frame direction(?:, ([^()]{1,90}))?\)',re.I)
    seen={}
    for direction,side,_ in axes.findall(text):
        seen.setdefault(direction.lower(),set()).add(side.lower())
    bad={k for k,v in seen.items() if len(v)>1}
    if not bad:return clip
    def orient(m):
        if m[1].lower() not in bad:return m[0]
        return 'toward screen '+m[2].lower()+(', '+m[3] if m[3] else '')
    out=deepcopy(clip)
    for b in out['director_beats']:
        for k in ('action','result'):b[k]=axes.sub(orient,b[k])
    for target in (out,out.get('render_spec',{})):
        for k in ('action','opening','closing','entry_state','exit_state','camera'):
            if isinstance(target.get(k),str):target[k]=axes.sub(orient,target[k])
    return out


def clean_reverse(clip):
    """An unbound foreground shoulder would introduce a person with no identity.
    Keep the reverse eyeline from the listener's position, without making them visible.
    Do not hide an actual participant or modify a locked camera.
    """
    roles=clip.get('visible_roles') or []
    names=clip.get('screen_names') or {}
    cam=clip.get('render_spec',{}).get('camera','')
    if len(roles)!=1 or not clip.get('director_beats') or not isinstance(cam,str) or any(
            clip.get(k) for k in ('camera_contract','approved_setup_count','camera_segments',
                                  'dialogue_timeline','locked','completion_split')):
        return clip
    for role,alias in names.items():
        if role in roles or not alias:continue
        from .character_names import unique_first
        first=unique_first(alias,names)
        token='(?:'+re.escape(alias)+'|'+re.escape(first)+')' if first else re.escape(alias)
        phrasing=r"\bover "+token+r"(?:'s|’s) shoulder(?: shot)?\b"
        if not re.search(phrasing,cam,re.I):continue
        if any(l['speaker']==role for l in clip.get('dialogue',[])):continue
        out=deepcopy(clip)
        def clean(text):
            text=re.sub(phrasing,"clean reverse angle from just beside the lens, single subject",text,flags=re.I)
            return re.sub(r"\b(?:next to|beside) "+token+r"(?=\s*(?:[.,;]|$))","at the near edge of the frame",text,flags=re.I)
        for obj in [out,out['render_spec'],*out['director_beats'],*(out.get('action_beats') or [])]:
            if not isinstance(obj,dict):continue
            for k in ('action','result','opening','closing','entry_state','exit_state','camera'):
                if isinstance(obj.get(k),str):
                    obj[k]=clean(obj[k])
                    if re.search(r'\b'+token+r'\b',obj[k]):return clip
        return out
    return clip


def split_motion(clip,rule):
    """Isolate a time-varying appearance from the *visible* proof a still can provide.
    Only when the motion is independently grounded in an actual photographed beat.
    Never relax hands, absences, character identity, camera anchors or negative constraints.
    """
    # A still shows the adjacency of a path and its landmark. Cardinal
    # direction belongs to blocking, provided that the actor is explicitly
    # at that landmark and the heading is independently in the opening.
    if (set(rule)=={'location'} and clip.get('director_beats') and not clip.get('camera_contract')
            and not clip.get('locked') and not clip.get('dialogue')):
        loc=rule['location']
        parts=re.fullmatch(r"([a-zA-Z ]{0,50}\b(?:path|trail|road|lane)) (north|south|east|west) of ([a-zA-Z ]{1,50})",loc,re.I)
        opening=clip.get('entry_state','')
        if parts and isinstance(opening,str):
            way,bearing,mark=parts.groups()
            if (re.search(r'\b(?:at|beside|by) (?:[a-z]+ ){0,4}'+re.escape(mark.split()[-1])+r'\b',opening,re.I)
                    and re.search(r'\bfacing '+bearing+r'\b',opening,re.I)
                    and re.search(r'\b'+re.escape(way.split()[-1])+r'\b',opening,re.I)):
                return {'location':way+' adjacent to '+mark},['Opening geography only: '+loc+'.']
    if (not clip.get('director_beats') or not rule.get('present') or
            clip.get('camera_contract') or set(rule)-{'present'}):return rule,[]
    beats=' '.join(str(b.get(k,'')) for b in clip['director_beats'] for k in ('action','result'))
    static=[]; cues=[]
    for item in rule['present']:
        pulse=re.fullmatch(r'flickering ((?:(?:faint|dim|bright|warm|pale|blue|red|yellow|orange) ){0,3}(flame|light|glow))',item,re.I)
        fade=re.fullmatch(r'((silhouette|portrait|drawing|image)(?: pattern)?) fading to blank',item,re.I)
        if pulse and re.search(r'\b'+pulse[2]+r'\b.{0,24}\b(?:dims?|flickers?|brightens?)\b',beats,re.I):
            static.append(pulse[1])
            cues.append('The '+pulse[2].lower()+' flickers during its change in brightness.')
        elif fade and re.search(r'\b'+fade[2]+r'\b.{0,18}\bfades? to blank\b',beats,re.I):
            static.append(fade[1])
            cues.append('The '+fade[2].lower()+' must be visible before the fade to blank.')
        else:static.append(item)
    return (dict(rule,present=static),cues) if cues else (rule,[])
