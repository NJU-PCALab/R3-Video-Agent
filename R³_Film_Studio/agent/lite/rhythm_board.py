"""Fit short exchanges to screen time before detailed blocking; protected clocks bypass this pass."""
import math
import re


def estimated(lines):
    from .production_board import line_seconds
    return sum(line_seconds(x) for x in lines)+.18*max(0,len(lines)-1)


def share(total,weights,lo,hi):
    """Constrained integer apportionment, preserving the total when feasible."""
    if any(a>b for a,b in zip(lo,hi)) or not sum(lo)<=total<=sum(hi):return None
    out=list(lo)
    # Allocate small integral frames, not independently rounded decimals.
    import heapq
    q=[((v+1)/w,i) for i,(v,w,m) in enumerate(zip(out,weights,hi)) if v<m]
    heapq.heapify(q)
    for _ in range(total-sum(lo)):
        _,i=heapq.heappop(q)
        out[i]+=1
        if out[i]<hi[i]:heapq.heappush(q,((out[i]+1)/weights[i],i))
    return out


def rebalance(scenes,budgets):
    if len(scenes)<2 or len(scenes)!=len(budgets):return budgets
    spoken=[estimated(s['dialogue']) for s in scenes]
    if sum(spoken)<sum(budgets)/24*.30:return budgets
    # Preserve the author's relative emphasis, move spare time toward actual exchanges.
    effort=[(.72*(x+3)/sum(y+3 for y in spoken)+.28*b/sum(budgets))
            for x,b in zip(spoken,budgets)]
    lo=[max(96,math.ceil((x*1.25+1)*24)) for x in spoken]
    hi=[max(l,round((x*2.4+6)*24)) for l,x in zip(lo,spoken)]
    return share(sum(budgets),effort,lo,hi) or budgets


def exchange_grid(scene,frames):
    """DP keeps answers near their stimulus, with separate room for reactions."""
    from .content import speech_units
    lines=scene['dialogue']
    n=len(lines)
    if not n or frames<96:return []
    def cost(block):
        here=estimated(block)
        sound=sum(speech_units(l['text'])[1]/(4 if speech_units(l['text'])[0]!='words' else 2.2)
                  for l in block)
        least=math.ceil(24*max(4,here+.85,sound+.81*len(block)))
        return least, max(least,min(360,round((here*1.85+3.8)*24)))
    # Determine compatible contiguous groups. Only whole utterances may be moved.
    table={(0,0):(0,[])}
    goal=frames/24/max(1,estimated(lines))
    for i in range(n):
        for j in range(i+1,min(n,i+5)+1):
            words=lines[i:j]
            low,high=cost(words)
            if low>360:break
            aim=min(15,max(4,estimated(words)*goal))
            score=(aim-9)**2/11
            if len(words)==1 and estimated(words)<2.2:score+=4
            if j<n and re.search(r'[?？—]$',words[-1]['text']):score+=2
            if len(words)>3:score+=(len(words)-3)*2
            for (end,k),(base,prev) in list(table.items()):
                if end!=i:continue
                row=(list(range(i+1,j+1)),low,high,aim)
                if (j,k+1) not in table or base+score<table[j,k+1][0]:
                    table[j,k+1]=(base+score,prev+[row])
    options=[]
    for (end,k),(score,groups) in table.items():
        if end!=n:continue
        ids,lo,hi,aim=zip(*groups)
        duration=share(frames,aim,lo,hi)
        if duration:
            options.append((score+abs(k-frames/216),[(indices,t) for indices,t in zip(ids,duration)]))
    if not options:return []
    return [dict(line_ids=ids,frames=t,seconds=round(t/24,3))
            for ids,t in min(options,key=lambda x:x[0])[1]]


CUE = re.compile(r"\b(?:speaks?|says?|utters?|murmurs?|whispers?|shouts?|asks?|replies|retorts?|answers?|voice|spoken|dialogue|mouths|mouth (?:his|her|the|a|their) (?:line|words?)|talks?|pronounces?|saying|speaking|delivers? (?:his |her |their |the )?line|line delivery)\b",re.I)


def visual_field(value):
    """Normalize visual metadata only. Preserve the literal speech ledger elsewhere."""
    if not isinstance(value,str) or CUE.search(value):return value
    from .dialogue_integrity import SPEECH,REPORTED
    value=re.sub(r'\s+(?:per|matching|consistent with|as in|following|same as)\s+(?:the\s+)?(?:prior|previous|last|preceding)\s+(?:exit\s+|entry\s+|shot\s+|clip\s+)?(?:state|pose|position|blocking|composition)\s*(?=[.,;]|$)','',value,flags=re.I)
    # Quoted visible lettering is data. Keep the surface and text, never relax speech checks.
    def inscription(m):
        if SPEECH.search(m[2]) or REPORTED.search(m[2]):return m[0]
        return m[1]+m[2]
    value=re.sub(r"""(\b(?:printed|embroidered|marked|engraved|inscribed|painted|stamped|carved|written)\s+with\s+(?:(?:the|a)\s+)?(?:[a-z]+\s+)?(?:characters?|letters?|text|inscription|label)\s+)['"“‘]([a-z0-9][a-z0-9 -]{0,48})['"”’]""",inscription,value,flags=re.I)
    def print_label(m):
        text=m['text']
        if SPEECH.search(text) or REPORTED.search(text):return m[0]
        return m['medium']+' '+text+' '+m['kind']
    return re.sub(r"""(?P<medium>\b(?:embroidered|printed|engraved|carved|inscribed|painted|written|stitched))\s+['"“‘](?P<text>[A-Za-z0-9][A-Za-z0-9 &'’-]{0,60})['"”’]\s+(?P<kind>characters?|lettering|text|letters?|inscription|logo|glyphs?|markings?)\b""",print_label,value,flags=re.I)


def clean_text(value,names):
    value=visual_field(value)
    if not isinstance(value,str):return value
    value=re.sub(r'\s*\((?:matches?|matching|same as|continues?) (?:the )?(?:prior|previous|last) (?:exit |entry )?(?:state|pose|position)\)','',value,flags=re.I)
    value=re.sub(r'\bvoice recorder\b','audio recorder',value,flags=re.I)
    for k in sorted(names,key=len,reverse=True):
        if re.search(r'[\u3400-\u9fff]',k) and isinstance(names[k],str):
            value=value.replace(k,names[k])
    return value


from functools import lru_cache

@lru_cache(maxsize=256)
def _physical_direction(s,silent):
    from .dialogue_integrity import visual_only
    _,audit=visual_only({'action':s},silent=silent)
    if 'action' in audit.get('fallback_fields',[]) or audit.get('removed_units') or audit.get('trimmed_units'):
        raise ValueError('Use an observable gesture or prop change without reported speech or timing: '+s[:110])

def check_physical(values, lines=()):
    """A physical patch has no authority to add or reassign speech, even to a visible role."""
    for s in values:
        if not isinstance(s,str) or not s.strip():raise ValueError('Missing physical direction')
        if CUE.search(s) or any(l.get('text') and len(l['text'])>=3 and l['text'] in s for l in lines):
            raise ValueError('Photograph gestures only. Remove speech, mouth and speaker instructions from: '+s[:120])
        _physical_direction(s,not lines)


BRIEF="""
DIRECT THE SCENE as moving evidence. Use the rehearsal cards below. Each card groups consecutive
script line IDs, NOT camera setups. Prefer the proposed cards. Only regroup whole adjacent lines around a new
decision within the 4–15 s limit if you return every ID once, in order. The supplied frames
reserve the actors' speaking time. Perform gestures WHILE voices run. Any necessary separate
silent insert should be an internal beat for the shooting director unless it truly stands alone.
Stage gestures during the exchange. Never describe the meaning of a line as a second action
(e.g. requests, explains, announces). Do not describe an empty set with a visible actor already working.
Begin amid the exchange. Finish on the last consequence; no waiting, repeated reveal or slow motion.
If the scene includes post_action, complete this payoff after the lines by staging it in the last card or adding a dedicated brief wordless card with line_ids:[]; preserve the visible consequence. Finish at the specified instant. Follow the approved screenplay and established time, eyelines, positions and prop ownership.
Make each physical action caused by the previous one. Do not stage impossible object placements,
simultaneously held props, or a countdown spanning several clips. Reveal a timer only when it fires.
Return {"clips":[{"title":"short label","line_ids":[1,2],"visible_roles":["registered role names"],
"asset_ids":["registered set and prop IDs"],"opening":"place, light, blocking and grip",
"director_beats":[{"action":"one concrete gesture by a named actor","result":"new visible fact"},
{"action":"the listener acts on it","result":"state entering the next clip"}],
"camera":"neutral composition","cut_reason":"what changes the next intention"}]}.
Give one or more distinct, short physical beats as needed. Identify each action owner using exact English
screen_names. Respond to every turn physically. Use original names in visible_roles. Reserve quoted dialogue,
who speaks and delivery entirely for line_ids. NO speaks, says, asks, replies, tells, mouth, talks,
voice, statement, inferred thoughts, rephrased speech or timecodes in ANY staging. Keep English visual fields
compact. Never repeat an action from prior_exit. Include relevant approved set and prop references in
asset_ids. Do not invent any asset. Character portraits and audio references are handled by the host.
When necessary include offscreen_line_ids, offscreen_voice_only_roles, character_states, asset_requirements
(only for a real change from the registered state, e.g. {"image_id":{"holding":["object"]}}; never character name keys or lists as values; do not request default clothing), reference_views, or a camera_contract for a
continuous endpoint action. No separate duration math, render_spec, caption or camera_segments.
The host compiles those fields and preserves exact line ownership. Include any mandatory opening_payoff.
"""



class DirectionLanguageError(ValueError):
    """Only the named visual fields require translation. Dialogue is immutable."""
    def __init__(self, slots, aliases):
        self.aliases=tuple(x for x in aliases if isinstance(x,str) and x)
        self.slots = slots
        super().__init__('Translate visual directions into English, not speech: '+', '.join(slots))


def check_direction_language(rows,names):
    slots={}
    def check(path,value):
        if isinstance(value,str):
            value=clean_text(value,names)
            if re.search(r'[\u3040-\u30ff\u3400-\u9fff]',value):
                slots[path]=value
    for i,row in enumerate(rows):
        if not isinstance(row,dict):continue
        spec=row.get('render_spec') or {}
        for key in ('opening','camera'):
            if row.get(key):check(f'{i}.{key}',row[key])
            elif isinstance(spec,dict) and spec.get(key):check(f'{i}.render_spec.{key}',spec[key])
            elif key=='opening':check(f'{i}.entry_state',row.get('entry_state'))
        beats=row.get('director_beats')
        if isinstance(beats,list):
            for n,b in enumerate(beats):
                if isinstance(b,dict):
                    for k in ('action','result'):check(f'{i}.director_beats.{n}.{k}',b.get(k))
    if slots:raise DirectionLanguageError(slots,names.values())


def merge_directions(original,slots,aliases,reply,*,project=False):
    from copy import deepcopy
    values=reply.get('translations')
    if project and isinstance(values,dict):
        # Reject proposed paths outside the exact failed fields. Discard only
        # inert protocol echoes, never a field, speaker or action assignment.
        values={k:v for k,v in values.items() if not (
            k in ('correction','instructions_only') and isinstance(v,str))}
    if set(reply)!={'translations'} or not isinstance(values,dict) or set(values)!=set(slots):
        raise ValueError('Return only translations for all supplied keys.')
    out=deepcopy(original)
    for path,value in values.items():
        if not isinstance(value,str) or not re.search('[a-zA-Z]',value):
            raise ValueError('Nonempty English direction required.')
        def owners(s):
            return {a for a in aliases if re.search(r'(?<![A-Za-z])'+re.escape(a)+r'(?![A-Za-z])',s,re.I)}
        if owners(value)!=owners(slots[path]):
            raise ValueError('Preserve exactly the same actor aliases in each field.')
        if project:
            from .preparation import display_value
            card=out['clips'][int(path.split('.')[0])]
            artwork=list(card.get('on_screen_text',[]))
            display_value(slots[path],artwork)
            value=display_value(value,[])
            if artwork:card['on_screen_text']=artwork
        value=visual_field(value)
        check_physical([value])
        node=out['clips']
        parts=path.split('.')
        for part in parts[:-1]:node=node[int(part) if part.isdigit() else part]
        node[parts[-1]]=value
    return out

def expand(raw,grid,scene,frames,assets,names,*,reviewer=None,local_repair=False):
    check_direction_language(raw,names)
    if not all(isinstance(c,dict) for c in raw):raise ValueError('Use one object per card.')
    proposed=[c.get('line_ids') for c in raw]
    if any(not isinstance(a,list) or any(type(x)!=int for x in a) for a in proposed):
        raise ValueError('Use original integer line IDs.')
    same=proposed==[g['line_ids'] for g in grid]
    if not same:
        if not all(isinstance(a,list) for a in proposed) or any(type(j)!=int for a in proposed for j in a) or [
            j for a in proposed for j in a]!=list(range(1,len(scene['dialogue'])+1)):
            raise ValueError('Give every original line ID exactly once. Follow the supplied rehearsal cards.')
        sets=[[scene['dialogue'][i-1] for i in a] for a in proposed]
        costs=[estimated(a) for a in sets]
        sizes=share(frames,[max(3,x+1.6) for x in costs],
                    [max(96,math.ceil((x+.85)*24)) for x in costs],
                    [min(360,round((x*1.8+4.8)*24)) for x in costs])
        if not sizes or any(n>360 for n in sizes):raise ValueError('Regrouping would rush or pad. Use supplied line_ids per card.')
    else:sizes=[g['frames'] for g in grid]
    problems=[]
    for j,(r,ticks) in enumerate(zip(raw,sizes)):
        ids=r.get('asset_ids')
        if not isinstance(ids,list) or any(not isinstance(x,str) or x not in assets for x in ids):
            raise ValueError('Use registered asset IDs.')
        if any(type(x)!=int for x in r['line_ids']):raise ValueError('Integer line IDs only')
        lines=[scene['dialogue'][i-1] for i in r['line_ids']]
        beats=r.get('director_beats')
        if not isinstance(beats,list) or not beats or any(not isinstance(b,dict) for b in beats):
            raise ValueError('Use physical action and result beats.')
        spec=r.get('render_spec') or {}
        if not isinstance(spec,dict):raise ValueError('Use an object for render_spec')
        from .performance_guard import gesture,occupied
        from .shot_intent import visible
        for b in beats:
            for key in ('action','result'):b[key]=gesture(blocking(visible(b.get(key)),names))
        opening_path='opening' if r.get('opening') else 'render_spec.opening' if spec.get('opening') else 'entry_state'
        camera_path='camera' if r.get('camera') else 'render_spec.camera'
        op=blocking(r.pop('opening',None) or spec.get('opening') or r.get('entry_state'),names)
        if not re.search(r'\b(?:enters?|walks? in|steps? into)\b',beats[0]['action'],re.I):
            op=occupied(op,r.get('visible_roles'))
        cam=clean_text(r.pop('camera',None) or spec.get('camera') or 'Eye-level medium shot.',names)
        if reviewer:
            rejected={}
            def checked(path,value):
                try:
                    return reviewer(value,lines,j)
                except ValueError:
                    if not local_repair or not isinstance(value,str) or not value.strip():
                        raise
                    rejected[f'{j}.{path}']=value
                    return value
            op=checked(opening_path,op)
            cam=checked(camera_path,cam)
            for ix,b in enumerate(beats):
                for k in ('action','result'):
                    b[k]=checked(f'director_beats.{ix}.{k}',b[k])
            if rejected:
                raise DirectionLanguageError(rejected,names.values())
        errors=[]
        for value in ([] if reviewer and local_repair else [op,cam]+[b[k] for b in beats for k in ('action','result')]):
            try:check_physical([value],lines)
            except ValueError as exc:errors.append(str(exc))
        if errors:problems.extend([f'Card {j+1}: {x}' for x in errors])
        r['entry_state']=op
        r['exit_state']=beats[-1]['result']
        r['render_spec']=dict(opening=op,action=beats[0]['action'],closing=r['exit_state'],camera=cam)
        if r.get('continuity_refs') is None:
            r['continuity_refs']=[x for x in ids if assets[x].get('kind')=='image' and not assets[x].get('speaker')
                                   and assets[x].get('role')!='character' and not x.startswith('char_')]
        # Supplied action must fit the card, including its genuine reaction. No invented tail.
        seconds=ticks/24
        physical=max(1,seconds-.8)
        if estimated(lines)>seconds-.35:raise ValueError('Regroup long utterances across more cards.')
        reason=r.pop('cut_reason',None) or (r.get('timing') or {}).get('cut_reason') or r.get('title')
        r['timing']=dict(action_s=round(physical,6),reaction_s=round(seconds-physical-(.35 if lines else 0)-.00001,6),
                         speech_over_action=True,hold_s=0,cut_reason=reason)


    if problems:
        raise ValueError('Replace all verbal comments with concrete gestures. Keep every line ID and speaker. '+' / '.join(problems[:10]))


def proportional_weights(rows):
    """Accept fractional shot shares if all can be rescaled without changing their ratio."""
    weights=[r.get('weight') for r in rows]
    if not weights or any(type(x) not in (float,int) or not 0<x<=1 for x in weights):
        return
    if min(weights)<.1 and min(weights)>=.001:
        for r in rows:
            r['weight']*=100


def blocking(value,names):
    """Keep the filmed gesture. Drop only separable narration, never an attributed utterance."""
    text=clean_text(value,names)
    if not isinstance(text,str):return text
    # A trailing continuity pointer is not the speech verb "state". Keep the
    # physical description; run all normal speech checks on the resulting clause.
    text=re.sub(r'(?<=\w) as (?:the )?(?:prior|previous) exit state(?=[.!;]?\s*$)',
                ' as before',text,flags=re.I)
    # Fixed phrases qualify only at the end of an otherwise complete physical clause.
    # Never transform an actual speech act into a silent gesture.
    for pattern in (r' (?:before|after) speaking',r' as (?:he|she|they) prepares? to speak',
                    r' mid[- ]sentence',r', (?:realizing|realising|aware that|understanding) [^,.;!?]+'):
        m=re.search(pattern+r'(?=[.!;]?\s*$)',text,re.I)
        if not m:continue
        start=text[:m.start()]
        if not re.search(r'\b(?:locks?|bobs?|shifts?|claps?|pulls?|walks?|sits?|rises?|leans?|turns?|steps?|holds?|lifts?|tightens?|blinks?|drops?|tilts?|grips?|looks?|widens?|pushes?|stops?|extends?|grabs?|pauses?|freezes?|glances?|narrows?|lowers?|raises?|reaches?|stares?|nods?|flinches?|recoils?|frowns?|furls?)\b',start,re.I):
            continue
        if re.search(r'["“”]|\d|\b(?:and|then|but|while|reaches|steps|lifts|moves|turns|drops|leaves)\b',m.group(),re.I):continue
        text=start+text[m.end():]
    return text


def price_final_action(rows,config):
    """Allow a compact, silent payoff with several distinct actions to finish at normal speed."""
    from . import duration_budget
    from copy import deepcopy
    if not rows or not duration_budget.enabled(config):return rows
    tail=rows[-1]
    if any(tail.get(k) for k in ('dialogue','dialogue_timeline','camera_segments','camera_contract')):return rows
    beats=tail.get('director_beats') or []
    if len(beats)<2:return rows
    # Count coordinated predicate groups. Do not expand a single glance, held look or cutaway.
    predicates=sum(1+len(re.findall(r'(?:,\s*(?:then |and )?|\s+(?:and|then)\s+)(?:[a-z]+s|[a-z]+es)\b',b['action'])) for b in beats)
    if predicates<4:return rows
    seconds=tail['seconds']
    target=min(9,1.25*predicates+.75)
    if seconds>=target:return rows
    cap=min(config['max_final_seconds'],config['target_seconds']*1.04)
    frames=min(round(target*24),int(cap*24)-sum(round(c['seconds']*24) for c in rows[:-1]))
    if frames<=round(seconds*24):return rows
    c=deepcopy(tail)
    c['seconds']=frames/24
    for tm in (c['timing'],c['production_timing']):
        tm['action_s']=round(tm['action_s']+(frames/24-seconds),6)
    c['production_timing'].update(planned_frames=frames,minimum_frames=frames,available_frames=frames,
                                   action_reserve_frames=frames-round(seconds*24))
    proposed=rows[:-1]+[c]
    return rows if duration_budget.issues(config,proposed) else proposed


def mixed_budget(scenes,budgets):
    """Protect dialogue in mixed shorts without redistributing the committed prefix.

    Only an *unpriced* penultimate exchange may need space from a wordless
    coda. Retain at least half the coda, with at least eight seconds, and
    never trim an explicit timing lock. No change unless the new grid fits.
    """
    if (len(scenes)<2 or len(scenes)!=len(budgets) or scenes[-1].get('dialogue')
            or not scenes[-2].get('dialogue') or budgets[-1]<=8*24
            or any(s.get(k) for s in scenes[-2:] for k in
                   ('locked','duration_locked','camera_contract','dialogue_timeline'))):
        return budgets
    src=budgets[-2]
    if exchange_grid(scenes[-2],src):return budgets
    limit=min(budgets[-1]//2,budgets[-1]-8*24,10*24)
    if limit>0 and exchange_grid(scenes[-2],src+limit):
        return list(budgets[:-2])+[src+limit,budgets[-1]-limit]
    return budgets
