"""Optional automatic-production checkpoint. No film rendering until every card passes."""
from copy import deepcopy
from . import binding_contract, completion_plan, duration_budget, production_sound, shooting_director
from .storage import Pending, read, write, sha


def progress(agent,phase,**data):
    folder=agent.s.run/'artifacts'/'real_media_gate'
    folder.mkdir(parents=True, exist_ok=True)
    write(folder/'progress.json',dict(phase=phase,**data))


def transcript(rows):
    # Splitting one long utterance is legal only when the ordered words and
    # the original speaker remain intact. A switch of speaker is a hard boundary.
    turns=[]
    for row in rows:
        for line in row.get('dialogue') or []:
            name,words=line['speaker'],line['text']
            if turns and turns[-1][0]==name:
                turns[-1][1]+=words
            else:
                turns.append([name,words])
    return turns


def confirm(script,clips):
    if not script or not script.get('scenes') or not clips:
        raise Pending('Missing screenplay or storyboard',status='needs_source_plan')
    ids=[c['id'] for c in clips]
    if len(set(ids))!=len(ids) or transcript(script['scenes'])!=transcript(clips):
        raise Pending('Check screenplay words, order and speakers before production',status='needs_source_plan')


def inspect_all(agent):
    store=agent.s
    plan=store.data['plan']
    folder=store.run/'artifacts'/'real_media_gate'
    # A resumed job must own its existing evidence, never a flag by itself.
    if store.data.get('full_preflight_receipt'):
        require_pass(store)
        publish_progress(agent,read(folder/'passed.json')['rows'])
        return
    if store.data.get('selected') or store.data.get('candidates'):
        raise Pending('Film already started before inspection',status='needs_input_reconciliation')
    progress(agent,'script')
    script=read(folder/'screenplay.json')
    confirm(script,plan['clips'])
    binding_contract.validate_source(plan,agent.config)
    prior=getattr(agent,'_completion_clip',None)
    try:
        # Resolve ALL cast voices first. Do not reuse character portraits or
        # clocks from another film, and do not fire an H3 film candidate.
        for n,clip in enumerate(plan['clips'],1):
            store.check_stop()
            progress(agent,'assets',index=n,total=len(plan['clips']))
            agent._completion_clip=clip
            agent.ensure_assets()
        completion_plan.prepare(agent)
        confirm(script,plan['clips'])
        for n,clip in enumerate(plan['clips'],1):
            store.check_stop()
            progress(agent,'coverage',index=n,total=len(plan['clips']))
            agent._completion_clip=clip
            if 'approved_setup_count' in clip:
                continue
            directed=shooting_director.direct(agent,deepcopy(clip))
            if directed.get('dialogue')!=clip.get('dialogue') or directed['id']!=clip['id']:
                raise Pending('Shooting director changed the script',status='needs_source_plan')
            directed['approved_setup_count']=len(directed.get('camera_segments') or []) or 1
            directed['action']=directed['render_spec']['action']
            # Keep the real speech clock through source validation and dispatch.
            directed=production_sound.lock_coverage(directed,agent.catalog())
            plan['clips'][n-1]=directed
            store.save()
        confirm(script,plan['clips'])
        duration_budget.admit(agent.config,plan['clips'])
        binding_contract.validate_source(plan,agent.config)
        write(folder/'coverage.json',plan['clips'])
        production_sound.preflight(agent)
        rows=read(folder/'passed.json')['rows']
        store.check_stop()
        if [r['clip_id'] for r in rows]!=[c['id'] for c in plan['clips']]:
            raise Pending('Incomplete inspection',status='needs_binding_clarification')
        plan['real_media_gate']=True
        store.data['full_preflight_receipt']=sha(folder/'passed.json')
        store.save()
        publish_progress(agent,rows)
    finally:
        agent._completion_clip=prior


def publish_progress(agent,rows):
    progress(agent,'passed',total=len(rows),shots=sum(r['shots'] for r in rows),
             lines=sum(r['lines'] for r in rows))


def require_pass(store):
    path=store.run/'artifacts'/'real_media_gate'/'passed.json'
    if (not (store.data.get('plan') or {}).get('real_media_gate') or not path.is_file()
            or store.data.get('full_preflight_receipt')!=sha(path)):
        raise Pending('Full-film approval missing or changed',status='needs_binding_clarification')
