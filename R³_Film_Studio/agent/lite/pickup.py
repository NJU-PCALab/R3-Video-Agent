"""A single silent action pickup, isolated in an authorized repair workspace."""
from copy import deepcopy
from . import binding_contract as bc,clip_structure as cs,coverage_fix,attempt_budget
from .storage import Pending,read,sha,write

def build(candidate,index,config):
    src=deepcopy(candidate['source_clip'])
    if not coverage_fix.target(src) or src.get('camera_contract'):
        raise ValueError('Pickup needs an approved key action without endpoint locks')
    src=coverage_fix.detail(src)
    cuts=cs.normalize(src.get('camera_segments'),src)
    if type(index) is not int or not 1<=index<=len(cuts):
        raise ValueError('Choose a real action setup')
    shot=cuts[index-1]
    if shot.get('speech_lines')!=[] or set(shot['visible_roles'])!=set(src['visible_roles']):
        raise ValueError('Only an isolated non-speaking setup with the same bound cast is eligible')
    refs=[x for x in candidate['references'] if x['kind']=='image']
    if not refs:raise ValueError('Keep real image bindings')
    spec={k:shot[k] for k in cs.FIELDS}
    key=coverage_fix.target(src)
    for k in ('camera_segments','coverage_insert','dialogue_timeline','_replan_direction','_replan_endpoints',
              'speech_over_action','cut_on','reveal','completion_split','state_checkpoints','offscreen_voice_only_roles'):
        src.pop(k,None)
    src.update(seconds=4,dialogue=[],line_ids=[],asset_ids=[x['id'] for x in refs],
               production_timing={},timing={},render_spec=spec,action=spec['action'],key_action=key,
               entry_state=spec['opening'],exit_state=spec['closing'],shot_design=spec,
               director_beats=[dict(action=spec['action'],result=spec['closing'])],
               action_beats=[dict(action=spec['action'],visible_result=spec['closing'])],silent_pickup=True)
    style=candidate['binding_contract'].get('film_visual_style')
    plan=dict(render_spec=spec,dialogue_timeline=[],asset_ids=src['asset_ids'],seconds=4)
    caption,binding=bc.compile(src,refs,config,plan,film_style=style)
    bc.validate(caption,src,refs,config,binding,film_style=style)
    if bc.dialogue_texts(caption) or binding['speaking_bindings']:raise ValueError('Unexpected speech in insert')
    return dict(source_clip=src,plan=plan,references=refs,caption=caption,binding_contract=binding)

def reserve(parent,run,cid,take):
    """One child may own an unspent parent slot, including across restarts."""
    import hashlib
    ledger=parent.parent/'.action_pickups'
    ledger.mkdir(exist_ok=True,mode=0o700)
    claim=ledger/hashlib.sha256(str((str(parent.resolve()),cid,take)).encode()).hexdigest()
    try:claim.symlink_to(run.resolve())
    except FileExistsError:
        if not claim.is_symlink() or claim.resolve()!=run.resolve():
            raise Pending('This parent action slot belongs to another repair')

def run(agent,ordered,parent,cfg):
    """Called only inside repair_run, under the child runner lock after parent SHA checks."""
    from . import completion_review
    s=agent.s
    if len(cfg['target_clips'])!=1 or cfg.get('score_only_clips') or s.run.resolve()==parent.resolve():
        raise Pending('An action pickup requires its own authorized single-target repair run')
    cid=cfg['target_clips'][0]
    row=next((x for x in ordered if x['clip']['id']==cid),None)
    if not row:raise Pending('Unknown parent clip')
    old=read(parent/'state.json')['candidates'][cid]
    original=next(c for c in old if c['take']==row['take'])
    if original['receipt']['sha256']!=row['receipt']['sha256'] or sha(row['receipt']['path'])!=row['receipt']['sha256']:
        raise Pending('Parent selection changed')
    take=max(x['take'] for x in old)+1
    if take>attempt_budget.limit(agent.config) or take>attempt_budget.limit(read(parent/'config.json')):
        raise Pending('No unspent parent slot available for the pickup',status='video_budget_exhausted')
    s.check_stop()
    proposed=build(original,cfg['action_insert_setup'],agent.config)
    proposed.update(take=take,plan_revision=s.data.get('plan_revision',0))
    reserve(parent,s.run,cid,take)
    items=s.data.setdefault('candidates',{}).setdefault(cid,[])
    if not items:
        items.append(proposed);s.save()
    item=items[0]
    if len(items)!=1 or any(item.get(k)!=v for k,v in proposed.items()):
        raise Pending('Reconcile the existing action pickup before further work')
    if not item.get('receipt'):
        attempt_budget.admit_gpu(s,agent.config,cid,take)
        item['receipt']=agent.media.render(f'{cid}_take_{take}',item['caption'],4,item['references'],
            seed=10000+int(cid.rsplit('_',1)[1])*100+take,dialogue_source=item['source_clip'],binding=item['binding_contract'])
        s.save()
    if not item.get('review'):
        item['review']=completion_review.review(agent,cid,item);s.save()
    quality=completion_review.quality(item['review'])
    result=dict(clip_id=cid,setup=cfg['action_insert_setup'],take=take,receipt=item['receipt'],
                parent_sha256=row['receipt']['sha256'],quality=quality,master_replaced=False)
    write(s.run/'action_pickup.json',result)
    raise Pending('Isolated action insert retained for boundary review. Master unchanged.',status='needs_boundary_review')
