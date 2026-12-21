"""Normalize optional lens proposals. Never rewrite approved beats, cast or dialogue."""
import re
from copy import deepcopy
from . import director_handoff as dh
from .storage import Pending

def key(s):
    return re.sub(r'[\s_-]+',' ',s.strip(' .').casefold())

VOCAB={k:{key(s):s for s in values} for k,values in
       [('size',dh.SIZES),('angle',dh.ANGLES),('move',dh.MOVES+('pan left','pan right','tilt down','tilt up','tracking easing to static'))]}
VOCAB['size'].update(ms='medium',mcu='medium close-up',cu='close-up',ecu='extreme close-up',ws='wide',mws='medium wide')
VOCAB['angle'].update(ots='over the shoulder',low='low angle',high='high angle')
VOCAB['move'].update({'locked off':'static','stationary':'static','push in slowly':'push in','slow push in':'push in','slow pull back':'pull back'})

def clean(reply,clip):
    if not isinstance(reply,dict):raise ValueError('Expected a camera proposal')
    out=deepcopy(reply)
    rows=out.get('camera_segments')
    if not isinstance(rows,list) or not rows or not all(isinstance(r,dict) for r in rows):
        raise ValueError('Missing camera setups')
    if not str(out.get('rationale') or '').strip() or not isinstance(out.get('rationale'),str):
        out['rationale']='Use the verified setup sequence.'
    names=clip.get('screen_names') or {}
    cast=clip.get('visible_roles') or []
    def actor(token):
        matches=[role for role in cast if key(token) in (key(role),key(str(names.get(role) or role)))]
        return matches[0] if len(matches)==1 else token
    for row in rows:
        for field in ('point_ids','speech_lines','visible_roles'):
            items=row.get(field)
            if items is None:continue
            if isinstance(items,(int,str)):items=[items]
            if not isinstance(items,list):raise ValueError('Expected a list of '+field)
            if field!='visible_roles':
                row[field]=[int(v) if isinstance(v,str) and re.fullmatch('[0-9]{1,4}',v.strip()) else v for v in items]
                continue
            roles=[]
            for v in items:
                if not isinstance(v,str):raise ValueError('Expected a registered actor')
                if key(str(row.get('size')))=='insert' and not row.get('speech_lines'):
                    v=re.sub(r'\s*\((?:(?:left|right) )?(?:hand|foot|fingers|wrist)\)$','',v,flags=re.I)
                roles.append(actor(v.strip()))
            row[field]=list(dict.fromkeys(roles))
        if 'visible_roles' not in row and (len(rows)==1 or not cast):row['visible_roles']=list(cast)
        if 'weight' not in row:row['weight']=1
        elif isinstance(row['weight'],str) and re.fullmatch(r'\d+(?:\.\d+)?',row['weight'].strip()):row['weight']=float(row['weight'])
        if not clip.get('director_beats'):continue
        for field,options in VOCAB.items():
            value=row.get(field)
            if value is None and field=='move':row[field]='static';continue
            if not isinstance(value,str):raise ValueError('Expected camera '+field)
            token=key(value)
            if field=='size':token=token.removesuffix(' shot')
            if field=='angle':
                m=re.fullmatch(r'(?:over the shoulder|ots) (?:of|from) (.+)',token)
                if m:
                    who=actor(m[1]); roles=row.get('visible_roles',[])
                    if who not in cast or who not in roles or len(roles)!=2:raise ValueError('Unclear foreground actor')
                    row['visible_roles']=[r+' (shoulder)' if r==who else r for r in roles]
                    token='over the shoulder'
            row[field]=options.get(token,value)
    return out

def original(agent,source,reason):
    if not agent.config.get('director_handoff') and not agent.config.get('studio_full_preflight'):
        agent.s.event('shooting_director_used_approved_coverage',clip_id=source['id'],reason=reason)
        return source
    spec=source.get('render_spec') or {}
    if not isinstance(spec,dict) or not all(isinstance(spec.get(k),str) and spec[k].strip() for k in ('opening','action','closing','camera')):
        agent.s.event('shooting_director_blocked',clip_id=source['id'],reason='Incomplete source direction')
        raise Pending('Missing original storyboard direction',status='needs_source_plan')
    result=deepcopy(source)
    agent.s.event('shooting_director_used_approved_coverage',clip_id=source['id'],reason=reason)
    return result

def coframed(agent,clip):
    """Protect two already requested wardrobe IDs from single-role alias collapse."""
    opening=(clip.get('render_spec') or {}).get('opening','')
    if not isinstance(opening,str) or not re.search(r'\bboth\b[^.!?]+\b(?:same (?:frame|composition|shot)|together)\b',opening,re.I):
        return clip
    from .production_assets import requirements
    _,blocked,_=requirements(clip)
    candidates=set(clip.get('asset_ids') or []) & set(clip.get('continuity_refs') or []) - blocked
    for role,b in (clip.get('character_stage_bindings') or {}).items():
        alias=(clip.get('screen_names') or {}).get(role)
        if not alias or role not in clip.get('visible_roles',[]) or b['image_asset_id'] not in (clip.get('asset_ids') or []):continue
        if len(re.findall(r'\b'+re.escape(alias)+r'\b',opening,re.I))!=2:continue
        family=agent.s.data.get('plan',{}).get('character_reference_stages',{}).get(role)
        if not family:continue
        others=[v['image_asset_id'] for v in family['stages'] if v['image_asset_id'] in candidates and v['image_asset_id']!=b['image_asset_id']]
        if len(others)==1 and others[0] not in clip.get('asset_requirements',{}):
            clip=deepcopy(clip)
            clip.setdefault('asset_requirements',{})[others[0]]={}
            agent.s.event('shooting_director_preserved_coframe',clip_id=clip['id'],asset=others[0])
    return clip
