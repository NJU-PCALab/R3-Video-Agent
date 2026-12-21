"""Carry story-owned physical events through coverage, revision, and H3 compilation."""
from copy import deepcopy
import re

SIZES = ('wide', 'medium wide', 'medium', 'medium close-up', 'close-up', 'extreme close-up', 'insert')
ANGLES = ('eye level', 'high angle', 'low angle', 'over the shoulder', 'profile', 'overhead', 'reverse')
MOVES = ('static', 'pan', 'tilt', 'tracking', 'push in', 'pull back', 'rack focus', 'handheld')

def sentences(parts):
    return ' '.join(p.strip().rstrip('.!?;') + '.' for p in parts if p.strip())


def foley(clip):
    if clip.get('director_sound_cues'):
        return sentences(clip['director_sound_cues'])
    hits = []
    for text in coverage_points(clip):
        for part in re.split(r'(?<=[.!?;])\s+',text):
            if (re.search(r'\b(?:knocks?|taps?|thuds?|clacks?|rattles?|rings?|creaks?|rustles?|footsteps?|chimes?)\b',part,re.I)
                    and not re.search(r'["“”<>\u3400-\u9fff]|\b(?:says?|speaks?|shouts?|whispers?|words?|dialogue|voice)\b',part,re.I)
                    and len(part)<240):
                hits.append(part)
    return sentences(dict.fromkeys(hits))


STAGING_NOTE = """
Write each beat as observable physical staging. The source line and its speaker are already stored separately.
Never translate, paraphrase, count, or explain dialogue in action, key_action, result or framing fields.
Use a change of posture, a glance landing on a real object or a change in distance instead.
Keep a near miss distinct from a collision. Do not describe contact sounds when the subjects never touch.
Do not direct simultaneous talking when dialogue is sequential. The opening continues the prior exit.
"""

def prepare(row, assets):
    beats = row.get('director_beats')
    if not isinstance(beats, list) or not beats:
        raise ValueError('Give each clip ordered director_beats with physical action and observable result.')
    for beat in beats:
        if not isinstance(beat, dict) or any(not isinstance(beat.get(k), str) or not beat[k].strip()
                                             for k in ('action', 'result')):
            raise ValueError('Each director beat needs an action and result.')
    anchors = row.get('continuity_refs')
    if not isinstance(anchors, list) or any(not isinstance(k,str) or k not in assets
            or assets[k].get('kind') != 'image' for k in anchors):
        raise ValueError('continuity_refs must be registered image IDs.')
    if not isinstance(row.get('asset_ids'), list) or not isinstance(row.get('render_spec'), dict):
        raise ValueError('A director handoff needs asset_ids and an explicit render_spec.')
    if any(not isinstance(k,str) for k in row['asset_ids']):
        raise ValueError('asset_ids must be registered identifiers.')
    row['asset_ids'] = list(dict.fromkeys([*row['asset_ids'], *anchors]))
    row['render_spec']['action'] = sentences([text for i,b in enumerate(beats) for text in ([b['action'], b['result']] if i < len(beats)-1 else [b['action']])])
    row['render_spec']['closing'] = beats[-1]['result']


def materialize(clip, proposed):
    beats = clip['director_beats']
    cursor = 0
    cuts = []
    for setup in proposed:
        if not isinstance(setup, dict):
            raise ValueError('Each setup must be an object.')
        ids = setup.get('beat_ids')
        if (not isinstance(ids, list) or not ids or any(type(i) != int for i in ids)
                or ids != list(range(cursor+1, cursor+len(ids)+1)) or ids[-1] > len(beats)):
            raise ValueError('Assign ordered consecutive beat_ids exactly once.')
        if any(setup.get(k) not in options for k, options in
               [('size', SIZES), ('angle', ANGLES), ('move', MOVES)]):
            raise ValueError('Choose registered size, angle and move.')
        row = deepcopy(setup)
        row.update(opening=beats[cursor-1]['result'] if cursor else clip['render_spec']['opening'],
                   action=' '.join(beats[i-1]['action'] + (' ' + beats[i-1]['result'] if i != ids[-1] else '')
                                   for i in ids),
                   closing=beats[ids[-1]-1]['result'],
                   camera=f"{setup['size']} shot, {setup['angle']}, {setup['move']}.")
        cuts.append(row)
        cursor = ids[-1]
    if cursor != len(beats):
        raise ValueError('Every approved beat must be filmed.')
    return cuts


def opening_deadline(source):
    """Only the first story scene can supply an explicit opening deadline."""
    import re
    # Ignore a later scene's clock. Use the first time-budget row or the
    # explicit opening paragraph; both are authoritative user text.
    rows = re.findall(r'(?m)^\s*\|\s*\d+\s*秒\s*\|\s*([^|\n]+)', source)
    text = rows[0] if rows else next((p for p in source.splitlines() if '开头前' in p), '')
    match = re.search(r'(?:开头前([一二两三四五六七八九十\d]+)秒|([一二两三四五六七八九十\d]+)秒[以内]{1,2})([^。！？\n]*)', text)
    if not match:
        return None
    value = match.group(1) or match.group(2)
    digits = dict(zip('一二三四五六七八九十两', [1,2,3,4,5,6,7,8,9,10,2]))
    seconds = int(value) if value.isdecimal() else digits.get(value)
    if seconds is None or seconds < 4:
        return None
    return {'seconds': seconds, 'quote': match.group(0)}


def check_deadline(rows, deadline):
    if not deadline:
        return
    total = 0
    for clip in rows:
        total += clip['production_timing']['planned_frames']
        if clip.get('opening_payoff') is True:
            if total <= deadline['seconds'] * 24:
                return
            break
    raise ValueError('The opening event '+repr(deadline['quote'])+' must be fully shown or heard by '
                     + str(deadline['seconds'])+' seconds. End its clip within that deadline; mark '
                     'that clip opening_payoff:true. Do not insert an establishing hold before the incident.')


def coverage_points(clip):
    return [beat[field] for beat in clip['director_beats'] for field in ('action','result')]


def visible_point(point):
    from .coverage_fix import physical
    point = physical(point)
    # Keep the physical fact when a director appends audience commentary.
    point = re.sub(r'\bstate(?=\s+(?:is|remains)\s+(?:now\s+)?(?:clearly\s+)?(?:visible|readable|legible)\b)',
                   '', point, flags=re.I)
    point = re.sub(r'(?<=\bvisible)\s+to\s+(?:the\s+)?(?:audience|viewers?)\b',
                   '', point, flags=re.I)
    return re.sub(r' {2,}', ' ', point).strip()


def photograph(clip, setups):
    points = [visible_point(point) for point in coverage_points(clip)]
    cursor = 0
    output = []
    for setup in setups:
        ids = setup.get('point_ids')
        if ids is None and type(setup.get('point_id')) is int:
            ids = [setup['point_id']]
        if ids is None and len(setups)==1:
            ids = list(range(1,len(points)+1))
        standalone = performance_setup(clip,setups,setup)
        if not standalone and (not isinstance(ids, list) or not ids or any(type(i) != int for i in ids) or
                ids != list(range(cursor+1, cursor+1+len(ids))) or ids[-1] > len(points)):
            raise ValueError('Use consecutive point_ids; cover each numbered action or consequence once.')
        # Preserve the stop in a continuous tracking move. No free-form suffix.
        if setup.get('move') in ('pan left','pan right','tilt down','tilt up','tracking easing to static'):
            # Keep only the known movement in the actual camera field.
            setup = dict(setup, move=setup['move'].split()[0], _verified_pan=setup['move'])
        else:
            setup = {k:v for k,v in setup.items() if k!='_verified_pan'}
        if any(setup.get(k) not in values for k,values in [('size',SIZES),('angle',ANGLES),('move',MOVES)]):
            raise ValueError('Choose a size, angle and move from the supplied lists.')
        opening = clip['render_spec']['opening'] if not output else 'Continue from the preceding setup on the same side of the established axis.'
        if not output and setup.get('visible_roles') != clip.get('visible_roles') and isinstance(setup.get('visible_roles'),list):
            label = lambda s: ''.join(str(s).casefold().split())
            names = {**{r:r for r in clip.get('visible_roles',[])}, **clip.get('screen_names',{})}
            mentions_cast = any((label(k) in label(opening) or label(v) in label(opening))
                                for k,v in names.items() if k not in setup['visible_roles'])
            if mentions_cast:
                visible=setup['visible_roles']
                def mentioned(text,inside):
                    return any((label(k) in label(text) or label(v) in label(text))
                               for k,v in names.items() if (k in visible)==inside)
                candidates=[s for s in re.split(r'(?<=[.!?])\s+',opening.strip())
                            if mentioned(s,True) and not mentioned(s,False)]
                # Keep the visible actor's own entry without repeating the coming action.
                opening=(sentences(candidates) if candidates else
                         'Isolate the active subject in the existing scene.' if visible else points[0])
        output.append(dict(setup, opening=opening, action='Maintain the established eyeline and position.' if standalone else sentences(points[i-1] for i in ids),
                           closing='Hold the established blocking.' if standalone else points[ids[-1]-1],
                           camera=f"{setup['size']} shot, {setup['angle']}, {setup.get('_verified_pan',setup['move'])}."))
        if not standalone:cursor = ids[-1]
    if cursor != len(points):
        raise ValueError('Some shooting points were omitted.')
    return output


def admit_image_shorthand(row):
    # The key already requires this reference image. A plain True on
    # that same key adds no requirement about subjects inside the picture.
    rules = row.get('asset_requirements')
    if not isinstance(rules, dict):
        return
    for ident, rule in rules.items():
        if isinstance(rule, dict) and rule.get('present') is True and ident in row.get('asset_ids', []):
            del rule['present']


def fit_reaction(row, scene):
    from .production_board import line_seconds
    timing = row.get('timing')
    ids = row.get('line_ids', [])
    if (not isinstance(timing,dict) or not isinstance(ids,list)
            or not all(type(i) is int and 0 < i <= len(scene['dialogue']) for i in ids)):
        return
    action = timing.get('action_s')
    reaction = timing.get('reaction_s')
    if type(action) not in (float,int) or type(reaction) not in (int,float) or not 0 <= reaction <= 15:
        return
    speech = sum(line_seconds(scene['dialogue'][i-1]) for i in ids) + max(0,len(ids)-1)*.18
    needed = (max(action,speech) if timing.get('speech_over_action') is True else action+speech) + (.35 if ids else 0)
    # Preserve a readable reaction and every spoken word; only shorten
    # surplus reaction time on an infeasible clip. Impossible action still fails.
    if 1 <= 15-needed < reaction:
        from math import floor
        timing['reaction_s'] = floor((15-needed)*24)/24

COUNT = re.compile(r'\b(once|twice|one|two|three|four|five|six|seven|eight|nine|ten|\d+)\b', re.I)
IMPACT = re.compile(r'\b(?:knocks?|knocking|knocked|taps?|tapped|raps?|rapped|strikes?|claps?|clapped|chimes?|rings?)\b', re.I)
NUMBERS = {word:i+1 for i,word in enumerate('one two three four five six seven eight nine ten'.split())}
NUMBERS.update(once=1,twice=2)

def counted_cues(beats):
    cues={}
    for beat in beats:
        for text in (beat['action'],beat['result']):
            for sentence in re.split(r'(?<=[.!?;])\s+',text):
                matches=list(COUNT.finditer(sentence))
                if len(matches)==1 and IMPACT.search(sentence):
                    value=matches[0][1].casefold()
                    count=int(value) if value.isdigit() else NUMBERS[value]
                    cues.setdefault(count,sentence.strip())
    return cues

def protect_signals(original, reviewed):
    cues=counted_cues(original.get('director_beats',[]))
    if len(cues)<2:
        return reviewed
    # Multiple signals form an ordered exchange. Keep the script-approved sound
    # facts even when a continuity edit improves the visible staging of the actor.
    out=deepcopy(reviewed)
    for beat in out['director_beats']:
        for key in ('action','result'):
            text=beat[key]
            found=counted_cues([{'action':text,'result':''}])
            for count in found:
                if key=='result' and count in cues:
                    beat[key]=cues[count]
    if list(cues)!=list(counted_cues(out['director_beats'])):
        # A missing signal cannot be recovered by inventing its source. Roll
        # back the entire physical sequence to the last approved ordered cues.
        out['director_beats']=deepcopy(original['director_beats'])
        out['render_spec']=deepcopy(original['render_spec'])
        out['entry_state']=original.get('entry_state',out.get('entry_state'))
        out['exit_state']=original.get('exit_state',out.get('exit_state'))
        # Carry the evidence of which performer was actually staged. An audible
        # cue can originate off screen; the source does not require a reverse.
        for beat in reviewed['director_beats']:
            for count in counted_cues([{'action':beat['action'],'result':''}]):
                if count not in cues:continue
                for org in out['director_beats']:
                    for field in ('action','result'):
                        if org[field]==cues[count]:
                            org[field]=beat['action']
    out['director_sound_cues']=list(cues.values())
    out['render_spec']['action']=sentences([p for beat in out['director_beats'] for p in (beat['action'],beat['result'])][:-1])
    out['render_spec']['closing']=out['director_beats'][-1]['result']
    out['action']=out['render_spec']['action']
    return out

def localize_speech_lines(rows, clip):
    """Translate scene numbers only when they match the entire occurrence sequence."""
    source = clip.get('line_ids')
    lines = clip.get('dialogue') or []
    if (not isinstance(source,list) or not source or len(source)!=len(lines)
            or any(type(i) is not int for i in source) or len(set(source))!=len(source)):
        return
    if not all(isinstance(r.get('speech_lines'),list) for r in rows):
        return
    observed = [i for row in rows for i in row['speech_lines']]
    if (all(type(i) is int for i in observed) and observed == source
            and observed != list(range(1,len(source)+1))):
        mapping = {number:i for i,number in enumerate(source,1)}
        for row in rows:
            row['speech_lines'] = [mapping[i] for i in row['speech_lines']]

def performance_setup(clip,setups,setup):
    """A reply may have no additional numbered gesture. Never consume a point for it."""
    if (not clip.get('dialogue') or len(setups)<2 or setup.get('point_ids')!=[]
        or setup.get('point_id') is not None or not isinstance(setup.get('visible_roles'),list)
        or not isinstance(setup.get('speech_lines'),list) or not setup['speech_lines']
        or setup.get('size') in ('insert','extreme close-up')):
        return False
    def flat(k):
        if not all(isinstance(s,dict) and isinstance(s.get(k),list) for s in setups):return []
        return [i for s in setups for i in s[k]]
    for k,n in [('point_ids',len(coverage_points(clip))),('speech_lines',len(clip['dialogue']))]:
        ids=flat(k)
        if len(ids)!=n or any(type(i)!=int or i!=j for j,i in enumerate(ids,1)):return False
    lines=[clip['dialogue'][i-1] for i in setup['speech_lines']]
    return all(l['speaker'] in setup['visible_roles']
               and (l.get('on_screen_or_offscreen') or 'on_screen')=='on_screen' for l in lines)



def named_image_requirements(row,assets,names):
    """Translate only unique, visible actor aliases and explicit physical predicates."""
    rules=row.get('asset_requirements')
    if not isinstance(rules,dict) or not rules:return
    visible=set(row.get('visible_roles') or [])
    normalized={}
    for alias,requirement in rules.items():
        ident=alias
        if alias not in assets:
            roles=[role for role,screen in names.items() if alias in (role,screen)
                   and (role in visible or screen in visible)]
            if len(roles)!=1:raise ValueError('Unknown or ambiguous image alias: '+str(alias))
            options=[k for k,a in assets.items() if k in row.get('asset_ids',[]) and
                     a.get('kind')=='image' and a.get('role')=='character' and
                     a.get('name') in (roles[0],names[roles[0]])]
            if len(options)!=1:raise ValueError('Use a unique registered actor image ID for '+alias)
            ident=options[0]
        if ident in normalized:raise ValueError('Duplicate state for '+ident)
        if isinstance(requirement,list) and requirement:
            parsed={}
            for item in requirement:
                part=re.fullmatch(r'(holding|wearing) ([^\n;]+)',item.strip(),re.I) if isinstance(item,str) else None
                if not part or re.search(r'\b(?:no|not|without|or|except|empty)\b',item,re.I):
                    raise ValueError('Use image ID mapped to holding/present string lists.')
                key='holding' if part[1].lower()=='holding' else 'present'
                parsed.setdefault(key,[]).append(part[2].strip() if key=='holding' else item.strip())
            requirement=parsed
        # Translate explicit prop states from incoming boards only. Keep ambiguous cases strict.
        if isinstance(requirement,dict) and assets[ident].get('kind')=='image' and assets[ident].get('role')=='prop':
            if len(requirement)==1 and ('placed' in requirement or 'covered' in requirement):
                key=next(iter(requirement))
                value=requirement[key]
                if isinstance(value,list) and len(value)==1:value=value[0]
                if isinstance(value,str) and value.strip() and not re.search(r'[;\n]|\b(?:no|not|without|except|or|uncovered|never)\b',value,re.I):
                    if key=='covered':
                        cover=re.sub(r'^(?:covered (?:by|with) |with |by )','',value.strip(),flags=re.I)
                        if cover.strip():requirement={'present':['covered with '+cover]}
                    else:
                        parts=re.split(r',\s*(?=covered (?:with|by) )',value.strip(),maxsplit=1,flags=re.I)
                        if parts[0].strip():
                            requirement={'location':parts[0].strip()}
                            if len(parts)==2:requirement['present']=[parts[1]]
        if isinstance(requirement,dict) and assets[ident].get('role')=='character':
            # Normalize positive appearance facts only. Negative states,
            # exclusions and hands must still use the typed predicates.
            requirement=dict(requirement)
            for field in list(requirement):
                if not re.fullmatch(r'(?:(?:clothing|garment|outfit|costume|wardrobe|appearance|visible|visual)_(?:state|details?|marks?|modifications|attributes|features)|clothing|wardrobe|attire)',field):continue
                items=requirement[field]
                if isinstance(items,str):items=[items]
                if (not isinstance(items,list) or not items or not isinstance(requirement.get('present',[]),list)
                    or any(not isinstance(x,str) or not x.strip() or re.search(
                        r'[;\n]|\b(?:no|not|without|absent|or|except|empty|hidden|missing|holding|remove[ds]?|never|none|exclude[ds]?)\b',x,re.I) for x in items)):
                    raise ValueError('Separate present, absent and holding facts for '+ident)
                requirement.pop(field)
                requirement['present']=[*requirement.get('present',[]),*(x.strip() for x in items)]
        if isinstance(requirement,dict) and 'wearing' in requirement:
            worn=requirement['wearing']
            if not (assets[ident].get('role')=='character' and isinstance(worn,list) and worn
                    and isinstance(requirement.get('present',[]),list) and all(isinstance(w,str) and w.strip()
                    and not re.search(r'[;\n]|\b(?:no|not|without|or|except|empty)\b',w,re.I) for w in worn)):
                raise ValueError('wearing must be a positive, explicit list for one character.')
            requirement=dict(requirement)
            requirement.pop('wearing')
            requirement['present']=list(dict.fromkeys([*requirement.get('present',[]),
                *('wearing '+re.sub('^wearing +','',w.strip(),flags=re.I) for w in worn)]))
        # Preserve explicit physical marks as positive, localized state predicates.
        if isinstance(requirement,dict) and assets[ident].get('role')=='character':
            marks=[k for k in requirement if k in ('body_mark','left_forearm','right_forearm')]
            if marks:
                requirement=dict(requirement)
                present=requirement.get('present',[])
                if not isinstance(present,list) or not all(isinstance(x,str) for x in present):
                    raise ValueError('Expected a present list for '+ident)
                present=list(present)
                for field in marks:
                    items=requirement.pop(field)
                    if isinstance(items,str):items=[items]
                    if not isinstance(items,list) or not items:raise ValueError('Empty body mark')
                    for item in items:
                        if (not isinstance(item,str) or not item.strip()
                                or re.search(r'[;\n]|\b(no|not|without|absent|or|except|empty|missing|remove|removed|holding|hidden|never|none)\b',item,re.I)
                                or not re.search(r'\b(mark|burn|scar|bruise|tattoo|scratch|wound|birthmark)\b',item,re.I)
                                or (field!='body_mark' and re.search(r'\b'+('left' if field.startswith('right') else 'right')+r'\b',item,re.I))):
                            raise ValueError('Ambiguous body mark for '+ident)
                        present.append(item.strip() if field=='body_mark' else item.strip()+' on '+field.replace('_',' '))
                requirement['present']=list(dict.fromkeys(present))
        # A positive visual state is a predicate, not a new instruction or
        # a new asset ID. Keep the relation as well as every literal object.
        if isinstance(requirement,dict) and assets[ident].get('kind')=='image':
            requirement=dict(requirement)
            core={'present','absent','holding','empty_hands','view','location'}
            for field in list(requirement):
                if field in core:continue
                value=requirement[field]
                items=[value] if isinstance(value,str) else value
                relation=' '.join(field.lower().split('_'))
                if not (re.fullmatch(r'[a-z]+(?: [a-z]+){0,4}',relation)
                        and re.search(r'\b(?:tied to|[a-z]{3,}ed|[a-z]{3,}ing|position|orientation|placement|location|state|appearance|condition|surface|texture|color|colour|features?|details?|markings?|pattern|shape|contents?|configuration|material)\b',relation)
                        and not re.search(r'\b(?:placed|covered|excluded|hidden|not|no|without|holding|empty|offscreen|forbidden|removed|missing|speech|saying|speaking|wearing|avoided|unavailable|invisible|absent|allowed|blocked|uncovered|voice|text|prompt|ignore|ignored|instructions?)\b',relation)
                        and isinstance(items,list) and items and isinstance(requirement.get('present',[]),list)
                        and all(isinstance(x,str) and x.strip() and not re.search(r'[;\n<>]|\b(?:not|no|without|absent|or|except|empty|hidden|missing|holding|remove[ds]?|never|none|avoid|exclude[ds]?|says?|speaks?|ignore)\b',x,re.I) for x in items)):
                    raise ValueError(f'Invalid image predicate {ident}.{field}. Use present, absent, holding (string lists), empty_hands (boolean), location or view (string). Preserve the full relationship as a phrase inside its field, never as a key. Keep the same registered IDs.')
                requirement.pop(field)
                requirement['present']=[*requirement.get('present',[]),*(relation+' '+x.strip().replace('_',' ') for x in items)]
        normalized[ident]=requirement
    row['asset_requirements']=normalized
