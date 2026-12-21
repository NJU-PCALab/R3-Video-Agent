"""Keep incidental wardrobe placement continuous across a cut, with the original discrepancy on record."""
import json
import re
from copy import deepcopy

from .storage import Pending, key, read, sha, write

MARKER = re.compile(r'\b(?:badge|insignia|name\s?tag)\b|工牌|胸牌|胸章|徽章|领章|名牌',re.I)
SITE = r'(?:collar|lapel|chest(?:\s+pocket)?|breast\s+pocket|sleeve)(?:\s+flap)?'
PLACEMENTS = {'chest_pocket':'chest pocket','chest':'chest','collar':'collar','lapel':'lapel','sleeve':'sleeve'}
MODE = 'continuity_of_incidental_wardrobe'


def accessory(rule, protected):
    if set(rule)!= {'present'} or len(rule['present'])!=1 or MARKER.search(protected):
        return None
    name=re.fullmatch(r'(.+?)\s+(?:pinned\s+to|on|attached\s+to)\s+(?:the\s+)?(?:left\s+|right\s+)?'+SITE,
                      rule['present'][0],re.I)
    if not name or not re.fullmatch(r'(?:(?:faded|cloth|fabric|embroidered|work|employee|staff|metal|small|worn|old|name|uniform) +)*(?:badge|insignia|name ?tag)',name[1],re.I):
        return None
    return name[1].strip()


def safety_context(agent,clip,plan,identity,rule):
    state=agent.s.data
    config=agent.config
    spec=config.get('industrial_production') or {}
    if (spec.get('version')!='production_studio' or spec.get('input_mode')!='original' or
            spec.get('locked_asset_views') or spec.get('locked_asset_states') or not state.get('selected')):
        return None
    previous=state['selected'][-1]
    scene=clip.get('scene_id') or clip.get('scene')
    if not scene or scene!=(previous['clip'].get('scene_id') or previous['clip'].get('scene')):
        return None
    keys=('title','action','dialogue','render_spec','action_beats','entry_state','exit_state','state_checkpoints','screen_state')
    if not getattr(agent,'source','').strip():
        return None
    locks=[agent.source,config.get('protected_requirements',{}),config.get('task_contract',{}),
           {k:clip.get(k) for k in keys},{k:plan.get(k) for k in ('render_spec','framing_emphasis')}]
    script=agent.s.run/'artifacts/screenplay_2.json'
    if not script.is_file():
        return None
    locks.append(read(script).get('scenes',[]))
    item=accessory(rule,json.dumps(locks,ensure_ascii=False))
    if not item:
        return None
    selected_take=next((c for c in state.get('candidates',{}).get(previous['clip']['id'],[]) if c['take']==previous['take']),{})
    prior=next((r for r in selected_take.get('references',[]) if r['id']==identity and r.get('kind')=='image'),None)
    if not prior or prior.get('character_stage_authority',{}).get('sha256')!=prior['sha256']:
        return None
    return item,previous,prior


def reconcile(agent,asset,rule,root,clip,plan):
    from . import production_assets as images
    context=safety_context(agent,clip,plan,asset['id'],rule)
    if context is None:
        return None
    item,previous,prior=context
    stage=asset.get('character_stage_authority') or {}
    if (not stage.get('role') or stage.get('stage')!=prior['character_stage_authority'].get('stage') or
            stage.get('role')!=prior['character_stage_authority'].get('role') or
            not asset.get('view_manifest') or prior.get('view_manifest')!=asset['view_manifest']):
        return None
    source=previous['receipt']
    if sha(source['path'])!=source['sha256'] or sha(prior['path'])!=prior['sha256']:
        raise Pending('Previous shot or costume reference changed',status='needs_asset_repair')
    identity=key([MODE,clip['id'],source['sha256'],asset['sha256'],prior['sha256'],rule])
    folder=root/'continuity_bindings'/identity
    record=folder/'manifest.json'
    value=read(record,attempts=1)
    if value is None:
        folder.mkdir(exist_ok=True,parents=True)
        stills=[]
        for n,frac in enumerate((.35,.60,.85)):
            frame=min(source['frames']-1,round(source['frames']*frac))
            p=folder/f'prior_frame_{frame}.png'
            if not p.is_file():
                agent.media.command([agent.media.ffmpeg,'-nostdin','-y','-v','error','-threads','1','-i',source['path'],
                    '-vf',f'select=eq(n\\,{frame})','-frames:v','1','-threads','1',p])
            stills.append({'label':f'Previous selected film at {frame/24:.3f} seconds','path':str(p)})
        def valid(v):
            if (v.get('placement') not in (*PLACEMENTS,'unclear') or v.get('on_film') not in ('same','unclear','contradicts')
                    or type(v.get('same_costume'))!=bool or not isinstance(v.get('evidence'),str) or not v['evidence'].strip()):
                raise ValueError('Invalid wardrobe placement observation')
            return v
        observation=agent.models.json('production/continuity_wardrobe/'+identity,
            'Observe the existing reference and three stills from the preceding selected film. Locate the named costume '
            'item in the reference. Separately report whether the real film confirms the same placement, it is too '
            'small to localize, or the film contradicts it. Inspect the garment, identity, and clothing changes. '
            'Never infer an unreadable location. Return {placement:"chest_pocket|chest|lapel|collar|sleeve|unclear",'
            'on_film:"same|unclear|contradicts",same_costume:bool,evidence:"specific visual details"}.',
            {'item':item},provider='doubao',media=[{'path':prior['path'],'label':'Actual reference used by preceding selected take'},*stills],
            max_tokens=1000,validate=valid)
        value={'version':MODE,'asset_id':asset['id'],'source_sha256':asset['sha256'],'previous_clip':previous['clip']['id'],
               'previous_film_sha256':source['sha256'],'prior_reference_sha256':prior['sha256'],'original_rule':rule,
               'previous_film_frames':[{**v,'sha256':sha(v['path'])} for v in stills],'observation':observation,'accepted':False}
        if observation['same_costume'] and observation['on_film']!='contradicts' and observation['placement'] in PLACEMENTS:
            effective={'present':[item+' on the '+PLACEMENTS[observation['placement']]]}
            actual=images._inventory(agent,prior,root)['facts']
            check=images._conform(agent,prior,asset,effective,actual)
            value.update(rule=effective,facts=actual,review=check,accepted=check['verdict']=='accept')
            if value['accepted']:
                value['selected']={'path':prior['path'],'sha256':prior['sha256']}
        write(record,value)
    if (not value['accepted'] or value['original_rule']!=rule or value['prior_reference_sha256']!=prior['sha256']
            or value['previous_film_sha256']!=source['sha256']):
        return None
    return {**prior,'production_asset_state':str(record),'visual_state_description':value['facts']['description'],
            'wardrobe_continuity_change':{'previous_clip':previous['clip']['id'],'film_sha256':source['sha256'],
            'on_film':value['observation']['on_film'],'original':rule,'effective':value['rule'],'record':str(record)}}


def apply_to_source(clip,refs):
    changes={r['id']:r['wardrobe_continuity_change'] for r in refs if r.get('wardrobe_continuity_change')}
    if not changes:
        return clip
    target=deepcopy(clip)
    for ident,change in changes.items():
        target['asset_requirements'][ident]={**target['asset_requirements'][ident],**change['effective']}
    target['wardrobe_continuity_changes']=changes
    return target
