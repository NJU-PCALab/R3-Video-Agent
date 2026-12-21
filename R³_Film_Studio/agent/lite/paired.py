"""Per-clip instances of one canonical actor. No extra cast member or cloned voice."""
import re


def required(clip):
    return set(clip.get('asset_requirements') or {}) & set(clip.get('continuity_refs') or ())


def additional(clip, role, ref):
    b=clip.get('character_stage_bindings',{}).get(role)
    a=ref.get('character_stage_authority') or {}
    if not b or ref.get('id')==b['image_asset_id'] or ref.get('id') not in required(clip):
        return False
    return (role in clip.get('visible_roles',()) and a.get('role')==role
        and a.get('stage') and a['stage']!=b['stage'] and a.get('asset_id')==ref['id']
        and a.get('canonical_image_asset_id')==b['canonical_image_asset_id']
        and a.get('sha256') and a['sha256']==ref.get('sha256') and ref.get('kind')=='image')


def instances(clip,refs,primary,subject_count=None):
    out={}
    for ref in refs:
        role=(ref.get('character_stage_authority') or {}).get('role')
        if role and role in primary and additional(clip,role,ref):
            if (primary[role].get('image_sha256',primary[role].get('sha256'))==ref['sha256']
                or any(v['role']==role and (v['stage']==ref['character_stage_authority']['stage'] or v['image_sha256']==ref['sha256']) for v in out.values())):
                raise ValueError('Repeated image or stage cannot establish a different simultaneous form')
            out[ref['id']]=dict(role=role,stage=ref['character_stage_authority']['stage'],
                image_asset_id=ref['id'],image_sha256=ref['sha256'],image_label=ref['h3_label'],
                subject_label=f'<Subject {(subject_count or len(primary))+len(out)+1}>')
    return out


# Match explicit form references, never infer a second performance from line order.
CUES=(
    (r'青衣|靛青|蓝衣|藍衣',r'indigo|blue|cyan'),
    (r'白衣|白袍|白衫',r'white'),
    (r'红衣|紅衣|红袍',r'red|scarlet|crimson'),
    (r'黑衣|黑袍',r'black'),
    (r'离魂|魂魄|幽魂',r'soul|ghost|spirit'),
    (r'卧病|病体|病中',r'bedridden|sick|ailing'),
    (r'年老|老年|暮年',r'elderly|aged|old'),
    (r'年少|少年|年轻|青年',r'young|youth|younger'),
)


def choose(line,extra,clip):
    role=line['speaker']
    variants=[v for v in extra.values() if v['role']==role]
    if not variants or line.get('on_screen_or_offscreen')=='off_screen':return None
    main=clip['character_stage_bindings'][role]
    options=[main,*variants]
    explicit=line.get('speaker_stage') or line.get('stage_id')
    if explicit:
        found=[v for v in options if explicit in (v['stage'],v['image_asset_id'])]
        if len(found)!=1:raise ValueError('Dialogue stage is outside its visible cast family')
        return None if found[0] is main else found[0]
    delivery=str(line.get('delivery',''))
    scores=[]
    for v in options:
        name=v['stage']+' '+v['image_asset_id']+' '+v.get('description','')
        name=re.sub(r'[_-]',' ',name).lower()
        tokens=set(re.findall('[a-z]+',name))
        scores.append(sum(bool(re.search(zh,delivery) or re.search(r'\b(?:'+en+r')\b',delivery,re.I))
            and bool(tokens.intersection(en.split('|'))) for zh,en in CUES))
    return options[scores.index(max(scores))] if max(scores)>scores[0] and scores.count(max(scores))==1 else None


def label_forms(value,extra,subjects):
    for v in extra.values():
        base=subjects[v['role']]
        words=set(re.findall('[a-z]+',(v['stage']+' '+v['image_asset_id']).lower()))
        for _,en in CUES:
            alternatives='|'.join(sorted(words.intersection(en.split('|'))))
            if alternatives:
                value=re.sub(r'(\b(?:'+alternatives+r')(?:[- ](?:robed|clad|gowned))?\s+)'+re.escape(base),
                             lambda m:m[1]+v['subject_label'],value,flags=re.I)
    return value

def separate_blocking(agent,clip,ref,rule):
    # Staging belongs to the photographed action, not the actor portrait.
    if set(rule)!={'present'} or clip.get('locked') or clip.get('camera_contract'):return rule
    text=str(clip.get('render_spec',{})).lower()
    for cue in rule['present']:
        words=re.findall('[a-z]+',cue.lower())
        if (len(words)<3 or words[0]!='position' or not any(w in words for w in ('inner','outer','left','right'))
            or any(w not in text.split() and not re.search(r'\b'+w+r'\b',text) for w in words[1:])):return rule
    agent.s.event('paired_staging_in_direction',clip=clip['id'],asset=ref['id'],staging=rule)
    return {}
