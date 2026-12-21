"""Deterministic location beds and action-synchronous foley; no new dialogue."""
import re

PLACES = (
    (r'photo studio|film counter|shutter cable|portrait studio|照相馆|摄影棚', 'a small indoor studio, a faint electric fixture buzz and muffled distant street wash'),
    (r'forest|woodland|树林|森林', 'a shaded forest with leaves moving softly in the distance'),
    (r'harbou?r|pier|quay|渡口|码头', 'soft water against pilings and air moving across the quay'),
    (r'classroom|school corridor|教室|校园', 'soft corridor reflections and distant footsteps'),
    (r'office|办公', 'soft ventilation and distant keyboard taps'),
    (r'rainy|下雨|雨夜', 'a light patter of rain reflecting the space'),
    (r'outdoor|street|exterior|街道', 'outdoor air moving over distant diffuse traffic'),
)
EVENTS = (
    (r'press.*shutter|shutter click|shutter fires', 'one dry shutter snap only on actual exposure'),
    (r'(?:slip|tuck|dig|put|pull|retriev|pocket).*pocket', 'a short cloth scrape at the pocket'),
    (r'coin', 'small metal clinks on contact'),
    (r'pull cord|strap|cable', 'soft cable movement only when touched'),
    (r'(?:adjust|turn|twist|ease).*lens|lens ring', 'subtle mechanical lens-ring friction'),
    (r'phone|smartphone', 'a very soft case rub as the phone changes grip'),
    (r'(?:sit|shift|pat|lean).*stool', 'a short dry wood creak under pressure'),
    (r'photo\b|paper|letter', 'a faint paper rustle only if handled'),
    (r'footstep|walk|step|stride', 'footfalls matching the visible steps'),
    (r'sleeve|lapel|vest|folds? .*arms|jacket', 'a close fabric swish on the movement'),
    (r'door', 'a soft latch sound only on contact'),
)
def design(caption, clip, config, native, bindings):
    place = str(clip.get('scene',''))+' '+str(clip.get('entry_state',''))+' '+str(clip.get('render_spec',{}))
    bed = next((bed for rx,bed in PLACES if re.search(rx,place,re.I)), 'a low continuous location bed with natural near and far depth')
    notes = []
    for idx,shot in enumerate(clip.get('camera_segments') or [clip.get('render_spec',{})],1):
        act = ' '.join(str(shot.get(k,'')) for k in ('action','closing'))
        fx = next((v for rx,v in EVENTS if re.search(rx,act,re.I) and v not in notes),None)
        if fx: notes.append(fx)
        if len(notes)==2: break
    text = 'Location perspective: '+bed+'. Keep the same acoustic space across cuts. '
    if notes: text += 'Sync each effect to its source once: '+'; '.join(notes)+'. '
    text += 'Bring the room and movement forward between phrases, underneath the foreground performance. '
    if bindings:
        text += ('Use distinct conversational rhythms and natural breath groups. Enter promptly on each cue. '
                 'React to the partner, not an audience. Preserve the marked words and voice assignments. ')
    return caption.replace('overall_soundscape:\n','overall_soundscape:\n'+text,1)

def lock_coverage(clip,catalog):
    """Honor approved shots; never ask a model to erase an insert to fit a clock."""
    from . import clip_structure as cs
    from .storage import Pending
    from copy import deepcopy
    row=deepcopy(clip)
    seg=row.get('camera_segments') or []
    count=row.get('approved_setup_count',len(seg) or 1)
    if count!=(len(seg) or 1):
        raise Pending("Coverage count changed after approval", status="needs_duration_plan")
    row['approved_setup_count']=count
    estimates=cs.performance_budget(row,catalog)
    row['_performance_budget']=estimates
    if not seg:return row
    try:
        try:
            cuts=cs.normalize(seg,row)
        except ValueError as e:
            if 'too short for its internal cuts' not in str(e):raise
            # Do not confuse one unusually slow audition with a hard minimum.
            # Bound the adjustment by the originally verified line estimates.
            plan=cs.performance_budget(row,[])
            row['_performance_budget']=[dict(m,estimated_speech_seconds=min(m['estimated_speech_seconds'],p['estimated_speech_seconds']),
                 basis='bounded_to_approved_timing') for m,p in zip(estimates,plan)]
            cuts=cs.normalize(seg,row)
        row['camera_segments']=cuts
        cs.speech_timeline(row,row['_performance_budget'])
    except ValueError as e:
        raise Pending('Approved setup timing requires review: '+str(e),status='needs_duration_plan') from e
    return row

def verify(clip,req,refs,binding):
    from .storage import Pending,sha
    from pathlib import Path
    def require(ok,reason):
        if not ok:raise Pending(reason,status='needs_binding_clarification')
    count=clip.get('approved_setup_count',len(clip.get('camera_segments') or []) or 1)
    require(count==(len(clip.get('camera_segments') or []) or 1),'Camera count changed')
    require(len(binding['speaking_bindings'])==len(clip.get('dialogue') or []),'Missing speaker binding')
    marks=re.findall(r'\[Shot (\d+)\]',re.sub(r'<d>.*?</d>','',req['prompt'],flags=re.S))
    if marks or count>1:
        require(marks==list(map(str,range(1,count+1))),'A planned camera setup was lost')
    require(len(refs)==len(req['conditions'])==len(binding['ordered_references']),'Reference count changed')
    for ref,item,cond in zip(refs,binding['ordered_references'],req['conditions']):
        path=Path(ref['path'])
        require(path.is_file() and path.suffix!='.dry-slot' and '__DRY_ONLY__' not in str(path)
                and path.as_uri()==cond['uri'] and ref['sha256']==item['sha256']==sha(path),
                'Unverified reference or stale media')
    require(0<req['target']['duration_seconds']<=15,'Invalid generator duration')
    for line in binding['speaking_bindings']:
        require(any(ref['kind']=='audio' and line['voice_sha256']==ref['sha256'] for ref in refs),'Unverified voice')

def preflight(agent):
    """Canonical real-media pass. Final per-take variants must pass again at dispatch."""
    from . import binding_contract as bc, completion_flow as cf, shooting_director
    from .storage import write,Pending
    from copy import deepcopy
    out=agent.s.run/'artifacts'/'real_media_gate'
    out.mkdir(parents=True,exist_ok=True)
    rows=[]
    prior=getattr(agent,'_completion_clip',None)
    try:
        clips=agent.s.data['plan']['clips']
        for index,c in enumerate(clips,1):
            agent.s.check_stop()
            if agent.config.get('studio_full_preflight'):
                from .full_precheck import progress
                progress(agent,'requests',index=index,total=len(clips))
            agent._completion_clip=c
            agent.ensure_assets()
            item=shooting_director.direct(agent,deepcopy(c))
            plan=cf.compile_plan(agent,item,{'decision':'generate','render_spec':item['render_spec']})
            from . import completion_memory,wardrobe_continuity,content
            if completion_memory.enabled(agent.config):
                plan['asset_ids']=cf.planned_reference_ids(agent,item,plan)
            plan['asset_ids']=list(dict.fromkeys([*plan['asset_ids'],*agent.resolve_character_anchors(item).get('continuity_refs',[])]))
            refs=agent.references(plan['asset_ids'],plan)
            fallbacks=[]
            item,refs=agent.capture_references(refs,item,plan,fallbacks)
            item=wardrobe_continuity.apply_to_source(deepcopy(item),refs)
            item.pop('reference_image_fallbacks',None)
            if fallbacks:item['reference_image_fallbacks']=fallbacks
            from . import shot_policy
            if shot_policy.enabled(agent.config) and isinstance(plan.get('shot_design'),dict):
                item['shot_design']=deepcopy(plan['shot_design'])
            from .asset_fallback import enabled as fallback_enabled
            described = (fallback_enabled(agent.config) and not item.get('dialogue') and not item.get('visible_roles')
                         and any('description' in f['requirements'] for f in fallbacks))
            if not refs and not described: raise Pending('Real reference set missing',status='needs_asset_repair')
            caption,binding=bc.compile(item,refs,agent.config,plan,film_style=agent.film_visual_style)
            bc.validate(caption,item,refs,agent.config,binding,film_style=agent.film_visual_style)
            req=agent.media.render(item['id']+'_take_1',caption,item['seconds'],refs,
                10000+int(item['id'].split('_')[-1])*100+1,dialogue_source=item,binding=binding,inspect_only=True)
            if any(m.get('basis')!='verified_active_speech_vad' for m in
                   content.speech_budget(item,agent.catalog())['utterances']):
                raise Pending('Voice timing lacks verified active speech',status='needs_voice_observation')
            entry=dict(clip_id=item['id'],shots=len(item.get('camera_segments') or []) or 1,
                lines=len(binding['speaking_bindings']),cue=binding.get('native_cue'),clock=item.get('_performance_budget'))
            if agent.config.get('studio_full_preflight'):
                entry['dialogue_sha256']=bc.digest([(x['speaker'],x['text']) for x in item.get('dialogue') or []])
            write(out/(item['id']+'.json'),dict(summary=entry,request=req,binding=binding,submitted=False))
            rows.append(entry)
    finally:agent._completion_clip=prior
    if not rows or [r['shots'] for r in rows]!=[c['approved_setup_count'] for c in agent.s.data['plan']['clips']]:
        raise Pending('Unapproved setup or incomplete plan',status='needs_binding_clarification')
    write(out/'passed.json',{'rows':rows,'mode':'actual_assets_no_film_dispatch'})
    agent.s.event('real_media_gate_passed',clips=len(rows),shots=sum(x['shots'] for x in rows))

def check_dispatch(store,folder,request,clip,refs,binding,config):
    from .storage import Pending,read,write
    from .binding_contract import digest
    if not clip:return
    if store.data.get('plan',{}).get('real_media_gate'):
        report=read(store.run/'artifacts'/'real_media_gate'/'passed.json') or {}
        row=next((e for e in report.get('rows',[]) if e['clip_id']==clip['id']),None)
        if not row or row['lines']!=len(binding['speaking_bindings']) or row['shots']!=(len(clip.get('camera_segments') or []) or 1):
            raise Pending('Real asset pass missing or changed coverage',status='needs_binding_clarification')
        if config.get('studio_full_preflight') and row.get('dialogue_sha256')!=digest([(x['speaker'],x['text']) for x in clip.get('dialogue') or []]):
            raise Pending('Approved dialogue or speaker changed',status='needs_binding_clarification')
    verify(clip,request,refs,binding)
    write(folder/'dispatch_validation.json',dict(request_sha256=digest(request),caption_sha256=binding['caption_sha256'],
          shots=len(clip.get('camera_segments') or []) or 1,ref_hashes=[r['sha256'] for r in refs]))
