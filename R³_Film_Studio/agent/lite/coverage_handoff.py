"""Reconcile director notation with registered roles, speech and real frame budgets."""
from copy import deepcopy
import re
from . import clip_structure as cs

NOTE = """
The only valid indices for speech_lines are the positive, local, one-based keys of
local_lines. Point IDs are independent. No scene indices or zero indices. Use the
local duration minima. Time between setups comes out of this same clip. Merge
adjacent compatible setups before dropping a physical beat. In the optical fields
use English names only. Never describe the content of speech in any action, result
or cut note. Keep a speaking face readable. A silent insert needs its own time.
Sum the frame minima before assigning views. If the sum is too large, group
adjacent points while keeping every line with its speaker. A change of size,
angle or visible subject must be readable at a cut. Use a changed framing
rather than a new label for the same view. For a change of route establish both options before the pivot.
When starting from rest, hold the established pose until the trigger has happened.
"""

def brief(clip):
    d=clip.get('dialogue') or []
    if not d:
        return {'local_lines':{},'available_frames':round(clip['seconds']*24),'silent_min_frames':cs.MIN_FRAMES}
    layout=cs.speech_layout([dict(speech_lines=[i+1]) for i in range(len(d))],d,allow_single=True,performance=clip.get("_performance_budget"))
    return {'local_lines':{str(i+1):dict(speaker=x['speaker'],text=x['text'],min_frames=layout[i][1]) for i,x in enumerate(d)},
            'available_frames':round(clip['seconds']*24),'silent_min_frames':cs.MIN_FRAMES}

def localize(rows,clip):
    from .director_handoff import localize_speech_lines
    d=clip.get('dialogue') or []
    ids=[i for row in rows for i in row['speech_lines']]
    if d and all(type(i) is int for i in ids) and ids==list(range(len(d))):
        for row in rows:row['speech_lines']=[i+1 for i in row['speech_lines']]
    elif all(type(i) is int for i in ids):
        localize_speech_lines(rows,clip)

def physical(text):
    from .dialogue_integrity import gesture_only
    text=gesture_only(text)
    # Remove a verbal gloss only when an independent gesture survives it.
    text=re.sub(r',\s*(?:speaks (?:his|her|the) [a-z -]+ line|(?:asks|teases) (?:why|how|if|whether|[A-Z][a-z]+ [A-Z][a-z]+ for) [^.;]+)(?=[.;]|$)','',text)
    text=re.sub(r'\s+as (?:he|she|they) finish(?:es)? speaking\b','',text,flags=re.I)
    text=re.sub(r'\b(presses (?:her |his |their )?lips together)(?: firmly)?(?=,| holding back| to hold back)',r'checks a smile',text,flags=re.I)
    text=re.sub(r', teases (?:her|him|them) for [^.;]+(?=[.;]|$)','',text)
    text=re.sub(r', setting up the transition to the next scene[^.;]*','',text)
    return text

def trim_delivery(row,clip):
    """When the named, visible speaker only describes a line already owned by this
    setup, keep their physical beat, never route the gloss to the renderer."""
    seq=row.get('speech_lines')
    if not seq or any(type(i)!=int or not 1<=i<=len(clip.get('dialogue',[])) for i in seq):return
    if list(seq)!=sorted(set(seq)):return
    # The visible last speaker must own the precise final clause. Never
    # strip a preceding speaker's action or move a line across a cut.
    line=clip['dialogue'][seq[-1]-1]
    name=clip.get('screen_names',{}).get(line['speaker'])
    if not name or line['speaker'] not in row.get('visible_roles',[]):return
    pat=re.escape(name)+r' asks (?:[A-Z][a-z]+ ){0,3}(?:why|how|if|whether) [^.;"“”<>\[\]]+\.?'
    if len(seq)>1:
        from .binding_timeline import visibility
        if any(visibility(clip['dialogue'][i-1].get('on_screen_or_offscreen') or 'on_screen')!='on_screen' or clip['dialogue'][i-1]['speaker'] not in row['visible_roles'] for i in seq):return
        if re.search(r'\b(?:and then|while|before|after|turns?|steps?|reaches?|grabs?|lifts?|drops?|stops?|walks?|moves?)\b',row['closing'],re.I):return
    if re.fullmatch(pat,row['closing']) and row['action'].rstrip('.').endswith(row['closing'].rstrip('.')):
        first=row['action'].rstrip('.')[:-len(row['closing'].rstrip('.'))].strip()
        if first and (len(seq)==1 or first.endswith('.')):
            row['action']=first
            row['closing']=first.rstrip('.').split('. ')[-1]+'.'

def absorb_tail(rows,clip):
    # Two successive silent reaction setups can share the final inclusive composition.
    # Neither speaking setup nor an insert may be discarded.
    if len(rows)<3 or not clip.get('dialogue') or clip.get('camera_contract') or clip.get('dialogue_timeline'):return rows
    a,b=rows[-2:]
    if a.get('speech_lines')!=[] or b.get('speech_lines')!=[]:return rows
    if not all(x.get('size') in ('medium','medium wide','wide','medium close-up') for x in (a,b)):return rows
    if not (isinstance(a.get('visible_roles'),list) and isinstance(b.get('visible_roles'),list)
            and all(isinstance(z,str) for z in a['visible_roles']+b['visible_roles'])
            and set(a['visible_roles'])<=set(b['visible_roles'])):return rows
    layout=cs.speech_layout(rows,clip['dialogue'],allow_single=True,performance=clip.get('_performance_budget'))
    if not layout or sum(x[1] for x in layout)<=round(clip['seconds']*24)+48:return rows
    if not a.get('cut_on') or not a.get('reveal'):return rows
    chosen=b
    if b.get('camera')==rows[-3].get('camera'):
        # Preserve a real reaction angle instead of creating an identical cut.
        # An insert, new subject or change of location needs the full setup.
        if (set(a['visible_roles'])!=set(b['visible_roles']) or not a.get('camera')
                or a['camera']==b.get('camera') or not a['visible_roles']
                or not re.search(r'\b(?:remain(?:s)? (?:stopped|still)|stationary|frozen|hold(?:s)? still)\b',b['action'],re.I)):
            return rows
        chosen=a
    return rows[:-2]+[dict(chosen,action=a['action']+' '+b['action'],opening=a['opening'],closing=b['closing'],
                            cut_on=a['cut_on'],reveal=a['reveal'],point_ids=(a.get('point_ids') or [a.get('point_id')])+(b.get('point_ids') or [b.get('point_id')]))]

def camera_roles(clip,entry):
    """Only a named listener in a two-person reverse can be a shoulder.
    A hidden speaker or an unregistered role must still require repair."""
    roles=entry.get('visible_roles')
    if entry.get('size')=='insert' and entry.get('speech_lines')==[] and isinstance(roles,list):
        aliases=clip.get('screen_names') or {}
        resolved=[]
        for value in roles:
            name=re.sub(r' \((?:hand|wrist|fingers|foot)\)$','',value,flags=re.I)
            matches=[r for r in clip.get('visible_roles',[]) if name in (r,aliases.get(r))]
            if len(matches)!=1:return
            resolved.append(matches[0])
        if len(resolved)==len(set(resolved)):entry['visible_roles']=resolved
        return
    if not isinstance(roles,list) or len(roles)!=2 or not all(isinstance(r,str) for r in roles):return
    angle=entry.get('angle')
    if angle not in ('reverse','over the shoulder','reverse over the shoulder'):return
    registered=set(clip.get('visible_roles') or [])
    names=clip.get('screen_names') or {}
    lines=clip.get('dialogue') or []
    seq=entry.get('speech_lines') or []
    if any(type(i)!=int or not 1<=i<=len(lines) for i in seq):return
    speaking={lines[i-1]['speaker'] for i in seq}
    actors=[]
    foreground=[]
    for value in roles:
        m=re.fullmatch(r"(.+?) \((?:partial )?shoulder\)",value,flags=re.I)
        name=m[1] if m else value
        possible=[r for r in registered if r==name or names.get(r)==name]
        if len(possible)!=1:return
        role=possible[0]
        actors.append(role)
        if m:foreground.append(role)
    if not foreground:return
    if len(foreground)>1 or foreground[0] in speaking or len(set(actors))!=2:
        raise ValueError('Keep the full face of the active speaker visible, only the listener may be a shoulder.')
    entry['visible_roles']=actors
    entry['_listener_shoulder']=True
    if angle=='reverse over the shoulder':entry['angle']='reverse'


def reconcile_same_actor(rows,clip):
    """Retain an explicitly timed second cue. Never move it, rewrite dialogue or swap speakers."""
    lines=clip.get('dialogue') or []
    if (len(lines)!=2 or not clip.get('director_beats') or
            any(clip.get(k) for k in ('camera_contract','dialogue_timeline','completion_split','camera_segments','offscreen_line_ids','offscreen_voice_only_roles'))):
        return
    role=lines[0].get('speaker')
    if (not role or clip.get('visible_roles')!=[role] or any(line.get('speaker')!=role or
            line.get('on_screen_or_offscreen')!='on_screen' for line in lines)):return
    # Only an unanchored short lead-in can precede a line explicitly cued on an action.
    if not re.fullmatch(r'小声默念|轻声|小声|低声|低声自语|quietly|softly',str(lines[0].get('delivery','')),re.I):return
    if not re.search(r'时开口|时出声|时说出|starts? (?:on|as)\b',str(lines[1].get('delivery','')),re.I):return
    if [i for r in rows for i in r['speech_lines']]!=[2,1]:return
    speaking=[r for r in rows if r['speech_lines']]
    if len(speaking)!=2 or any(r.get('visible_roles')!=[role] for r in speaking):return
    front,tail=speaking
    if (front is not rows[0] or front.get('size') not in ('medium','medium close-up','medium wide')
            or front.get('angle')!='eye level' or not isinstance(front.get('point_ids'),list)
            or len(front['point_ids'])<2 or front['point_ids'][0]!=1):return
    # Source order is authoritative. All photographed point IDs and cuts stay fixed.
    front['speech_lines']=[1,2]
    tail['speech_lines']=[]


def normalize_extras(rows,clip):
    """A silent collective already performing its approved beat is not a cast ID."""
    from . import shot_intent
    names=clip.get('screen_names') or {}
    if not clip.get('director_beats') or not clip.get('visible_roles') or not isinstance(names,dict):return
    reserved={str(v).casefold() for v in [*clip['visible_roles'],*names,*names.values(),*(x.get('speaker') for x in clip.get('dialogue') or [])]}
    for row in rows:
        roles=row.get('visible_roles') or []
        if row.get('speech_lines')!=[] or len(roles)!=1 or row.get('size') not in ('medium wide','wide','extreme wide'):continue
        group=roles[0].casefold()
        if group in reserved or group not in ('servants','attendants','guards','courtiers','passersby','villagers','guests','spectators'):continue
        ids=row.get('point_ids')
        if not isinstance(ids,list) or len(ids)!=1 or type(ids[0])!=int:continue
        from .director_handoff import coverage_points
        points=coverage_points(shot_intent.stage(clip))
        if not 1<=ids[0]<=len(points):continue
        point=points[ids[0]-1]
        if not re.match(r'^(?:the )?'+group+r'\b',str(point).strip(),re.I):continue
        if not re.search(r'\b'+group+r'\b',str(row.get('reveal','')),re.I):continue
        row['visible_roles']=[]


def prepare(raw,clip):
    rows=deepcopy(raw)
    if not isinstance(rows,list) or any(not isinstance(t,dict) or not isinstance(t.get('speech_lines'),list)
        or any(type(i) is not int for i in t['speech_lines'])
        or not isinstance(t.get('visible_roles',[]),list) or any(not isinstance(v,str) for v in t.get('visible_roles',[])) for t in rows):
        raise ValueError('Supply visible_roles as registered names and speech_lines as integer indices, including empty lists.')
    from .rhythm_board import proportional_weights
    proportional_weights(rows)
    localize(rows,clip)
    normalize_extras(rows,clip)
    reconcile_same_actor(rows,clip)
    if clip.get('director_beats'):
        from .director_handoff import photograph
        for entry in rows:
            if isinstance(entry,dict) and entry.get('angle') in ('low','high'):
                entry['angle']+=' angle'
            if isinstance(entry,dict):
                for field,allowed in [('move',('push in','pull back','rack focus')),('angle',('eye level','over the shoulder','high angle','low angle'))]:
                    token=entry.get(field)
                    if isinstance(token,str) and token.lower().replace('-',' ') in allowed:
                        entry[field]=token.lower().replace('-',' ')
                entry.pop('_listener_shoulder',None)
                camera_roles(clip,entry)
        from . import shot_intent
        rows=photograph(shot_intent.stage(clip),rows)
        shot_intent.preserve_direction(clip,rows)
        for row in rows:
            if row.pop('_listener_shoulder',False):
                row['camera']+=' Only the listener shoulder at frame edge. Keep the active face clear.'
    names=clip.get('screen_names') or {}
    for row in rows:
        for k in (*cs.FIELDS,'cut_on','reveal'):
            txt=row.get(k)
            if not isinstance(txt,str):continue
            if k=='camera':
                for role in sorted(names,key=len,reverse=True):
                    if role in row.get('visible_roles',[]) and re.search(r'[\u3400-\u9fff]',role) and isinstance(names[role],str):
                        txt=txt.replace(role,names[role])
            if k in ('cut_on','reveal'):
                if k=='cut_on':
                    # Physical boundary only. Do not import semantic line summaries.
                    for alias in names.values():
                        if isinstance(alias,str) and alias and re.fullmatch(re.escape(alias)+r' (?:finishes|completes) (?:delivering |asking |speaking )?(?:his |her |their )?(?:surrender line|speaking motion|question|line)(?: about [A-Za-z -]+)?\.?',txt):
                            txt=alias+' closes the mouth and holds the eyeline'
                    for alias in names.values():
                        if not isinstance(alias,str) or not alias:continue
                        if re.fullmatch(re.escape(alias)+r"(?: finishes (?:speaking (?:his|her|their) (?:goodbye |opening |final )?line|asking (?:why|how|whether|if) [a-zA-Z ]+)|'s jaw stops moving after speaking)\.?",txt):
                            txt=alias+' closes the mouth and holds the eyeline'
                if k=='reveal':
                    txt=re.sub(r'(?<=head) to speak\.?$|(?<=contact) to reply\.?$','',txt)
                    txt=re.sub(r'(eye contact with [A-Z][a-z]+(?: [A-Z][a-z]+)?) to reply\.?$',r'\1',txt)
                txt=re.sub(r', physical end of (?:first|second|last) line delivery$','',txt)
            row[k]=physical(txt)
        if clip.get('director_beats'):
            trim_delivery(row,clip)
            physical_performance(row,clip)
            reconcile_framing(row,clip)
    if clip.get('director_beats'):
        # An eye movement is invisible during a feet-only insert. Cut on the
        # visible held pose and let the following shot carry the glance.
        for prev,nxt in zip(rows,rows[1:]):
            if (prev.get('size')=='insert' and prev.get('visible_roles')==[]
                    and re.search(r'\b(?:feet|shoes|boots)\b',prev.get('action',''),re.I)
                    and re.search(r'\b(?:no movement|stationary|motionless|planted)\b',prev['action'],re.I)
                    and re.search(r'\bgaze shifts downward\b',str(nxt.get('cut_on')),re.I)
                    and re.search(r'\bglanc\w* down\b',nxt.get('action',''),re.I)):
                nxt['cut_on']='The planted feet hold still in the insert'
    from .coverage_fix import block_encounter
    return block_encounter(clip,absorb_tail(rows,clip)) if clip.get('director_beats') else rows

def fit(agent,clip,rows):
    """An exact frame allowance may be borrowed only from uncommitted film slack."""
    d=clip.get('dialogue')
    total=round(clip['seconds']*24)
    if len(rows)<2 or any(clip.get(k) for k in ('dialogue_timeline','camera_contract','completion_split')):return clip
    timing=clip.get('production_timing',{})
    reserve=timing.get('camera_reserve_frames',0)
    if type(reserve)!=int or not 0<=reserve<=48:reserve=0
    if not d and not reserve:return clip
    layout=cs.speech_layout(rows,d,allow_single=True,performance=clip.get("_performance_budget"))
    if not layout and d:return clip
    needed=sum(x[1] for x in layout) if layout else len(rows)*cs.MIN_FRAMES
    if needed<=total or needed>min(360,total+48):return clip
    from . import duration_budget as db
    if not db.enabled(agent.config) or 'plan' not in getattr(getattr(agent,'s',None),'data',{}):return clip
    seconds=needed/24
    proposed=db.local_reservations(agent,clip,seconds)
    from .shot_intent import camera_limit
    ceiling=camera_limit(clip)
    if needed>ceiling:return clip
    if db.issues(agent.config,proposed,agent.s.data['selected']):return clip
    actual=dict(clip,seconds=seconds)
    if reserve:
        actual['production_timing']=dict(timing,available_frames=ceiling,
            planned_frames=needed,camera_reserve_frames=0,extra_camera_frames=needed-total)
    return actual

def transition(clip):
    beats=clip.get('director_beats') or []
    if not beats:return
    action=' '.join(b['action']+' '+b['result'] for b in beats)
    if (len(clip.get('visible_roles') or [])==2 and clip.get('dialogue') and re.search(r'\b(?:asks?|question)\b[^.]{0,150}\bstops? walking abruptly\b',action,re.I)
            and re.search(r'\bstops? walking abruptly\b',action,re.I)
            and re.search(r'\b(?:walks?|walking|moving)\b',str(clip.get('entry_state'))+' '+str((clip.get('render_spec') or {}).get('opening','')),re.I)):
        return dict(before='Keep the pair moving through the question',contact='Show the listener halt in reaction to the end of the question',
                    after='Both are stationary and hold the visible reaction')
    if re.search(r'\bretract\w* (?:lifted |left |right |their )*(?:foot|feet)\b',action,re.I) and re.search(r'\bpivot\b',action,re.I):
        return dict(before='Establish both paths and the lifted foot in the originally intended direction',
                    contact='Show the foot pulling back and the body pivot toward the other path',
                    after='The pair starts down the newly chosen path')
    if re.search(r'\blifts? (?:her |his |their |left |right )*(?:foot|shoe|toe) off\b',action,re.I) and re.search(r'\bresume\w* walking\b',action,re.I):
        return dict(before='Both are still, one foot remains on the target',
                    contact='The foot lifts clear of the target before walking begins',
                    after='Walking resumes only after the release')


def physical_performance(row,clip):
    """Keep the observable action. Speech ownership comes only from the line ledger."""
    if not clip.get('director_beats'):return
    on=set()
    for i in row.get('speech_lines',[]):
        if type(i)!=int or i<1 or i>len(clip.get('dialogue',[])):return
        speaker=clip['dialogue'][i-1]['speaker']
        if speaker in row.get('visible_roles',[]):
            name=clip.get('screen_names',{}).get(speaker)
            if isinstance(name,str) and name:on.add(name)
    for field in ('action','closing','opening','reveal','cut_on'):
        value=row.get(field)
        if not isinstance(value,str) or re.search(r'["“”\[\]<>\u3400-\u9fff]',value):continue
        value=re.sub(r'\s+(?:as (?:he|she|they) speaks?|while delivering (?:his|her|their) (?:assigned )?line)(?=[.;,]|$)','',value,flags=re.I)
        if on and field!='cut_on':
            value=re.sub(r'\s+as (?:he|she|they) confirms? (?:he|she|they) (?:will|can|would) [^.,;!?]+(?=[.]|$)','',value,flags=re.I)
            for actor in on:
                name=r'\b'+re.escape(actor)
                value=re.sub('('+name+r') bites? (?:down )?on (?:his|her|their) (?:lower )?lip, knuckles whitening',r'\1 tightens the grip, knuckles whitening',value,flags=re.I)
                value=re.sub('('+name+r') biting (?:his|her|their) (?:lower )?lip and (?:his|her|their) clenched fist holding',r'\1 tightly holding',value,flags=re.I)
                value=re.sub('('+name+r') (claps?|puts?|places?) ((?:his|her|their) (?:other )?hand over (?:his|her|their) mouth)\b',r'In the closing reaction, \1 \2 \3',value)
            if len(row.get('visible_roles',[]))==1:
                value=re.sub(r'\bpresses (?:his|her|their) lips together to suppress a (grin|smile)\b',r'checks a \1.',value,flags=re.I)
            value=re.sub(r'\b(his|her|their) mouth (?:hangs|falls) open(?: slightly)? in (shock|quiet realization)(?: for half a second)?\b',r'\1 eyes widen in \2',value,flags=re.I)
        row[field]=value
    if not on:return
    # A second sentence glossing a line has no new blocking. Never drop the sole
    # visual action, a quote, a spatial clause or a cut marker.
    verbal=re.compile(r'(?:He|She|They) (?:formally commits? to |agrees? to |teases? |requires? (?:he|she|they) |shares? (?:his|her|their) .*news\b|references? .*as proof\b)[^.!?]*$',re.I)
    def clean(s):
        if not isinstance(s,str) or re.search(r'["“”<>\[\]\u3400-\u9fff]',s):return s
        parts=re.split(r'(?<=[.!?])\s+',s)
        def keep(unit):
            return (not verbal.fullmatch(unit.rstrip('.')) or
                re.search(r'[,;] (?:he|she|they) |(?:and|while|then|before|after) (?:he |she |they )?(?:turn|step|reach|lift|touch|pick|grab|walk|drop|open|close|pull|push|hand|writ|draw|tap|put|point|look)\w*',unit,re.I))
        return ' '.join(part for part in parts if keep(part))
    action=clean(row.get('action'))
    if not action and row.get('action') and row.get('reveal') and row.get('speech_lines'):
        # A spoken reaction may be the entire setup. Its reveal is already validated as visual.
        action='Maintain the established eyeline and position.'
    if action and len(action.split())>=3:
        row['action']=action
        closing=clean(row.get('closing'))
        if closing is not None:
            row['closing']=closing or re.split(r'(?<=[.!?])\s+',action.strip())[-1]


def reconcile_framing(row,clip):
    """The lens belongs to coverage. Keep the blocking and don't crop out a speaker."""
    members=row.get('visible_roles') or []
    aliases=clip.get('screen_names') or {}
    # Preserve a collective reaction using its two already registered subjects.
    # Do not infer an individual identity, add cast or change a line.
    if len(aliases)==2 and len(members)==2 and len(set(members))==2 and set(members)==set(clip.get('visible_roles',[])):
        names=[aliases.get(m) for m in members]
        if all(isinstance(n,str) and re.fullmatch(r'[A-Za-z][a-zA-Z -]*',n) for n in names):
            for k in ('action','closing'):
                val=row.get(k)
                if not isinstance(val,str) or re.search(r'["“”<>\[\]]',val):continue
                row[k]=re.sub(r'\b[A-Z][a-z]+ [A-Z][a-z]+ and [A-Z][a-z]+ [A-Z][a-z]+(?= are (?:still )?(?:laughing|smiling|sitting|standing|waiting|walking|running) (?:together|side by side|shoulder to shoulder)\b)', ' and '.join(names),val)
    lines=clip.get('dialogue') or []
    active={lines[i-1]['speaker'] for i in row.get('speech_lines',[]) if type(i)==int and 0<i<=len(lines) and lines[i-1]['speaker'] in members}
    if not active:return
    opening=row.get('opening')
    if not isinstance(opening,str) or 'point_ids' not in row:return
    match=re.match(r'^(?:(?:same|slightly wider|extreme|medium|tight) )*(?:close[ -]?up|(?:medium |wide |medium wide |two[ -])shot)(?: (?:of|on|framing))?[, :]+(.+)',opening,re.I)
    if not match:return
    subject=match[1].strip()
    if re.search(r'["“”<>\[\]]',subject) or not subject:return
    row['opening']=subject
    if not re.search(r'\b(?:hands?|fingertips?|fingers?|thumb|knuckles?|key|coins?|items?|objects?|document|paper|letter|receipt|phone|sign|prop_\d+)\b',subject[:65],re.I):return
    if not re.search(r'\b(?:close[ -]?up|macro|insert)\b',opening[:match.start(1)],re.I):return
    row['opening']=re.sub(r' pulls? back to (?:the |a )?two-shot[.]?$','',subject,flags=re.I)
    row['camera']=cs.speaker_framing('insert of hands',active,reverse=row.get('angle')=='reverse')
