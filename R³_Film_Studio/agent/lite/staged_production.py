"""Editable production stages. One stage operation owns one Store, including request receipts."""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile

from . import asset_lifecycle, asset_permissions, binding_contract, character_stages, clip_structure, content
from . import director_plan, drama, duration_budget, production_board
from .storage import lock, read, sha, write


DEFAULT_PROMPTS = {
    'screenplay': '围绕人物的选择、阻力和代价展开，用可拍的动作与自然对白写出转折和结尾。',
    'storyboard': '按观众需要看到的动作、听到的台词和人物反应安排景别、切点与时长。',
    'assets': '统一人物身份、服装、场景空间和道具状态，让每张图都能作为正式镜头的参考。',
}


def fingerprint(document):
    data = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def check(condition, message):
    if not condition:
        raise ValueError(message)


def owned(path, root):
    path = Path(path).resolve(strict=True)
    check(root in path.parents, 'Reference does not belong to this project.')
    return path


def valid_asset_specs(plan):
    specs = {}
    for item in plan.get('assets', []):
        check(isinstance(item, dict), 'Expected a storyboard asset object.')
        ident, kind = item.get('id'), item.get('kind', 'image')
        check(isinstance(ident, str) and 0<len(ident)<=160 and ident not in specs, 'Expected unique asset IDs.')
        check(not any(key in item for key in ('path', 'uri', 'sha256', 'native_worker', 'versions')),
              'Generated asset declarations cannot import files or supply execution receipts.')
        check((kind=='image' and item.get('generator') in (None,'qwen_image'))
              or (kind=='audio' and item.get('role')=='voice' and item.get('generator') in (None,'voice_design','voice_clone')),
              'A staged storyboard can declare generated reference images and character voices.')
        specs[ident] = item
    return specs


def transcript(row):
    lines=row.get('dialogue',[])
    check(isinstance(lines,list) and all(isinstance(line,dict) and isinstance(line.get('speaker'),str)
          and isinstance(line.get('text'),str) for line in lines),'Each dialogue line needs a speaker and literal text.')
    return [(line['speaker'], line['text']) for line in lines]


def sync_blocking(row,before,spec,assets):
    """Keep the approved handoff and the editable visual directions in one revision."""
    from .director_handoff import prepare
    if not before.get('director_beats'):return
    revised=row.get('director_beats')!=before['director_beats']
    if not revised and spec==before['render_spec'] and row.get('key_action')==before.get('key_action'):return
    check(not before.get('camera_contract') and not before.get('camera_segments') and not row.get('camera_segments'),
          'Regenerate locked setups before changing their staging.')
    if revised:
        beats=row.get('director_beats')
        check(isinstance(beats,list) and 1<=len(beats)<=16 and all(isinstance(b,dict) and set(b)=={'action','result'}
            and all(isinstance(v,str) and 0<len(v.strip())<=650 for v in b.values()) for b in beats),'Invalid staged beats.')
        probe=deepcopy(row)
        prepare(probe,assets)
        check(spec['action']==probe['render_spec']['action'] and spec['closing']==beats[-1]['result'],
              'Update visual action, final result and ordered beats together.')
    elif any(spec[k]!=before['render_spec'][k] for k in ('action','closing')):
        check(not before.get('key_action'),'Supply updated physical beats for this critical action.')
        row['director_beats']=[dict(action=spec['action'],result=spec['closing'])]
    if before.get('key_action') or row.get('key_action')!=before.get('key_action'):
        key=row.get('key_action')
        check(isinstance(key,dict) and set(key)=={'before','contact','after'} and
            all(isinstance(v,str) and 0<len(v.strip())<=500 for v in key.values()),'Cannot discard a protected action.')
    row.update(entry_state=spec['opening'],exit_state=spec['closing'],
               action_beats=[dict(action=spec['action'],visible_result=spec['closing'])])


def validate(stage, document, *, config, original=None, screenplay=None):
    """Validate an edited draft without a model call, filesystem input or state mutation."""
    check(isinstance(document, dict), 'Expected an editable stage document.')
    doc = deepcopy(document)
    cast = config['generation_contract']['cast']
    if stage == 'screenplay':
        doc = production_board.check_script(doc, cast)
        for scene in doc['scenes']:
            if 'seconds' in scene:
                seconds = scene['seconds']
                check(type(seconds) in (int,float) and math.isfinite(seconds) and seconds>0,
                      'Scene duration must be a positive finite number.')
        return doc
    if stage == 'assets':
        check(isinstance(doc.get('images'),list), 'Expected an image set.')
        ids=[row.get('id') for row in doc['images'] if isinstance(row,dict)]
        check(all(isinstance(x,str) and x for x in ids) and len(set(ids))==len(doc['images']), 'Duplicate or invalid reference image.')
        if original is not None:
            check(doc==original,'Image versions must come from reviewed generation results.')
        return doc
    check(stage=='storyboard' and screenplay is not None, 'Storyboard validation requires its approved screenplay.')
    script = validate('screenplay',screenplay,config=config)
    script_sha=fingerprint(script)
    check(doc.get('staged_screenplay_sha256',script_sha)==script_sha,'This storyboard belongs to a different screenplay revision.')
    specs = valid_asset_specs(doc)
    if original is not None:
        check({k:v for k,v in doc.items() if k not in ('clips','title')} ==
              {k:v for k,v in original.items() if k not in ('clips','title')},
              'The shot editor cannot replace the asset registry or execution contracts.')
    rows = doc.get('clips')
    check(isinstance(rows,list) and rows and all(isinstance(c,dict) for c in rows), 'Expected an ordered shot list.')
    lines = [line for scene in script['scenes'] for line in transcript(scene)]
    check(lines==[line for row in rows for line in transcript(row)],'Keep screenplay dialogue, speaker and order; edit dialogue in the screenplay.')
    if original is not None:
        check([c.get('id') for c in rows]==[c.get('id') for c in original['clips']],
              'Use storyboard generation to repartition or reorder its coverage.')
    for i, row in enumerate(rows):
        before = original['clips'][i] if original is not None else None
        if before:
            allowed={'title','render_spec','action','seconds','camera_segments'}
            if before.get('director_beats') and config.get('director_handoff'):
                allowed.update(('key_action','director_beats'))
            check({k:v for k,v in row.items() if k not in allowed}=={k:v for k,v in before.items() if k not in allowed},
                  'Edit the title, visual directions, camera setups or duration here.')
        spec=row.get('render_spec')
        check(isinstance(spec,dict) and all(isinstance(spec.get(k),str) and spec[k].strip() for k in clip_structure.FIELDS),
              'Each shot requires opening, action, camera and closing directions.')
        if before and row.get('action')!=before.get('action') and spec['action']==before['render_spec']['action']:
            spec['action']=row['action']
        if before and config.get('director_handoff'):
            sync_blocking(row,before,spec,specs)
        segments = row.get('camera_segments')
        if segments and config.get('director_handoff') and row.get('director_beats'):
            row['_performance_budget']=clip_structure.performance_budget(row,[])
        if segments:
            normalized=clip_structure.normalize(segments,row,cast=cast)
            if before and segments==before.get('camera_segments') and spec!=before.get('render_spec'):
                raise ValueError('Edit the individual setups for a multi-camera clip.')
            row['camera_segments']=normalized
            if before and segments!=before.get('camera_segments'):
                row['render_spec']={**spec,**clip_structure.source_direction(normalized)}
        if before and segments!=before.get('camera_segments') and 'approved_setup_count' in row:
            row['approved_setup_count']=len(segments or []) or 1
        if 'approved_setup_count' in row:
            check(row['approved_setup_count']==(len(segments or []) or 1),'Coverage changed without approval.')
        row['action']=row['render_spec']['action']
        seconds=row.get('seconds')
        check(type(seconds) in (float,int) and math.isfinite(seconds) and 4<=seconds<=15,
              'Each H3 clip must be 4–15 seconds.')
        frames=round(seconds*24)
        row['seconds']=frames/24
        timing=row.get('production_timing')
        if before and seconds!=before['seconds'] and timing:
            check(frames>=timing.get('minimum_frames',96), 'Duration would truncate the approved speech or action.')
            check(frames<=timing.get('available_frames',360), 'Duration exceeds the playable hold. Regenerate this storyboard.')
            timing['planned_frames']=frames
        check(all(ident in specs for ident in row.get('asset_ids',[])), 'Unknown shot reference.')
    doc['staged_screenplay_sha256']=script_sha
    plan=director_plan.validate(doc,config)
    duration_budget.admit(config,plan['clips'])
    check(not drama.planning_duration_issues(config,plan['clips'],[]),'The edited storyboard falls below the required film duration.')
    return plan


def install_board(agent, board):
    """Install native stage allocation and asset declarations. Safe after a partial save."""
    previous=agent.s.data.get('plan')
    check(not previous or previous==board,'This run already owns a different shooting plan.')
    character_stages.freeze_plan(agent.s,board,agent.config)
    agent.s.data['plan']=deepcopy(board)
    agent.s.data['plan_revision']=1
    for item in board['assets']:
        if item['id'] not in agent.s.data['assets']:
            agent.registry.declare(item['id'],item)
    agent.s.save()


def stage_artifact(agent):
    return agent.s.run/'artifacts'/'staged_output.json'


def snapshot_image(run, source, checksum):
    from PIL import Image
    source=Path(source)
    check(sha(source)==checksum, 'Reference image differs from its generation receipt.')
    with Image.open(source) as image:
        suffix={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp'}.get(image.format)
        check(suffix,'Unsupported staged image format.')
        image.verify()
    folder=run/'media'/'staged_images'
    folder.mkdir(parents=True, exist_ok=True)
    target=folder/(checksum+suffix)
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=folder,delete=False) as tmp:
            temp=Path(tmp.name)
        try:
            shutil.copyfile(source,temp)
            check(sha(temp)==checksum,'Image changed during import.')
            os.replace(temp,target)
        finally:
            temp.unlink(missing_ok=True)
    check(not target.is_symlink() and sha(target)==checksum,'Stored stage image changed.')
    return target


def image_record(agent, board_hash, ident, spec, actual):
    checksum=actual['sha256']
    target=snapshot_image(agent.s.run,actual['path'],checksum)
    record=agent.s.run/'artifacts'/'staged_images'/(fingerprint(ident)+'.json')
    # Model worker locations stay in their original private receipts. Approved bytes,
    # stage ancestry, review, prompt and generation identity travel with the film.
    version={k:deepcopy(actual[k]) for k in ('kind','sha256','version','review','feedback_accepted',
             'generator','prompt','character_stage_generation','character_age_defects','staged_parent_sha256',
             'visual_style_conflict','reference_use','scope_policy','minor_reference_proof','portrait_evidence',
             'stage_parent_path','reference_check','unscoped_review') if k in actual}
    version['path']=str(target)
    version['stage_attempts']=deepcopy(agent.s.data['assets'][ident].get('lifecycle_attempts',{}))
    value={'format':'r3_staged_image','storyboard_sha256':board_hash,'id':ident,'actual':version}
    if record.exists():
        check(read(record,required=True)==value,'Image slot already contains a different generation.')
    else:
        write(record,value)
    return {'id':ident,'name':spec.get('name') or ident,'role':spec.get('role','image'),
            'prompt':version.get('prompt',spec.get('prompt','')),'path':str(target),'sha256':checksum,
            'version':version['version'],'record_path':str(record),'record_sha256':sha(record),
            'review_status':'pass' if version.get('feedback_accepted') else 'needs_review',
            'review':deepcopy(version.get('review',{}))}


def verified_images(package, board, root):
    """Only adopt immutable records emitted by this project's stage runs."""
    if package is None:
        return {}
    check(isinstance(package,dict) and isinstance(package.get('images'),list),'Expected a generated image set.')
    specs=valid_asset_specs(board)
    check(package.get('storyboard_sha256')==fingerprint(board),'Image set belongs to a different storyboard revision.')
    results={}
    for card in package.get('images',[]):
        check(isinstance(card,dict),'Expected an image card.')
        ident=card.get('id')
        check(ident in specs and specs[ident].get('kind','image')=='image' and ident not in results,'Invalid image assignment.')
        path=owned(card['record_path'],root)
        check(path.parent.name=='staged_images' and path.parent.parent.name=='artifacts'
              and path.name==fingerprint(ident)+'.json' and sha(path)==card['record_sha256'],'Reference record mismatch.')
        record=read(path,required=True)
        actual=record.get('actual',{})
        media=owned(actual['path'],root)
        check(media.parent==path.parents[2]/'media'/'staged_images' and media.stem==actual.get('sha256')
              and media.suffix in ('.png','.jpg','.webp'),'Reference is not the private, approved stage image.')
        check(record.get('format')=='r3_staged_image' and record.get('id')==ident
              and record.get('storyboard_sha256')==package['storyboard_sha256']
              and actual.get('kind')=='image' and card.get('version')==actual.get('version')
              and card.get('path')==actual.get('path') and card.get('sha256')==actual.get('sha256')
              and sha(media)==actual['sha256'],'Reference no longer matches the approved bytes.')
        results[ident]=(card,actual)
    return results


def adopt(agent, ident, actual):
    row=agent.s.data['assets'][ident]
    actual={**deepcopy(actual),'path':str(snapshot_image(agent.s.run,actual['path'],actual['sha256']))}
    row['lifecycle_attempts']=deepcopy(actual.pop('stage_attempts',row.get('lifecycle_attempts',{})))
    row.update(versions=[actual],generation=actual['version'],pending_version=None,pending_prompt=None,
               active_reference_version=actual['version'],dependency_state='ready')
    if actual.get('reference_use') or actual.get('unscoped_review'):
        row['dependency_state']='ready_with_warnings'
    agent.registry.save()

def produce_images(agent, board, previous, ids, edits, prompt, root):
    install_board(agent,board)
    specs={ident:s for ident,s in valid_asset_specs(board).items() if s.get('kind','image')=='image'}
    check(ids is None or isinstance(ids,(list,tuple)) and all(isinstance(i,str) for i in ids),
          'Image IDs must be a list.')
    check(isinstance(edits,dict) and all(isinstance(k,str) and isinstance(v,str) and len(v)<=24000 for k,v in edits.items()),
          'Image edit instructions must map asset IDs to text.')
    selected=set(specs if ids is None else ids)
    check(selected<=set(specs) and set(edits)<=selected,'Image edit references an unselected image.')
    previous_rows=verified_images(previous,board,root)
    edits=dict(edits)
    for ident,(_,actual) in previous_rows.items():
        parent=(actual.get('character_stage_generation') or {}).get('canonical_image_asset_id')
        if parent!=ident and edits.get(parent):
            selected.add(ident)
            edits.setdefault(ident,'Match the updated canonical portrait while preserving the required life stage.')
    cards={ident:card for ident,(card,_) in previous_rows.items()}
    board_hash=fingerprint(board)
    for ident,(_,actual) in previous_rows.items():
        adopt(agent,ident,actual)
    # A stage child needs a real canonical parent, even when a single card was requested.
    families=board.get('character_reference_stages') or {}
    for family in families.values():
        if isinstance(family,dict) and selected.intersection(s.get('image_asset_id') for s in family.get('stages',[])):
            selected.add(family['canonical_image_asset_id'])
    order=sorted((i for i in specs if i in selected),
                 key=lambda i: bool(specs[i].get('character_stage') and specs[i].get('reference_asset_id')))
    for ident in order:
        agent.s.check_stop()
        spec=specs[ident]
        row=agent.s.data['assets'][ident]
        instruction=edits.get(ident,'')
        check(isinstance(instruction,str),'Image edit instructions must be text.')
        if ident in previous_rows and not instruction:
            continue
        if ident in previous_rows:
            parent=previous_rows[ident][1]
            canonical=character_stages.generation_parent(agent,ident)
            asset_permissions.assert_generation_allowed(agent.config,agent.s,{**spec,'id':ident},parent)
            character_stages.assert_generation_allowed(agent,ident,spec)
            parents=[parent]
            if canonical and canonical['sha256']!=parent['sha256']:
                parents=[canonical,parent]
            text='\n'.join(x for x in (spec.get('description'),spec.get('prompt'),prompt,
                'Edit the supplied reference image. Preserve the same identity and the unaffected visual details.',instruction) if x)
            qwen_age=agent.config.get('image_provider',{}).get('model')=='Qwen-Image-2.1'
            age_mode=character_stages.age_edit_mode(spec) if canonical and qwen_age and spec.get('description') else None
            render_parents=parents
            if age_mode:
                render_parents=[canonical]
                text=character_stages.age_edit_prompt(spec['description'],age_mode,text)
            name='studio_edit_'+fingerprint([ident,[p['sha256'] for p in parents],text])[:24]
            from . import film_style
            text = film_style.image_request_prompt(agent, name, text)
            style = film_style.for_agent(agent)
            image=agent.media.image(name,text,parents=render_parents,seed=int(fingerprint(name)[:8],16),
                                    **({'age_edit':age_mode} if age_mode else {}))
            review=agent.artifact('staged_review_'+name,lambda:agent.advisory('asset/studio_edit/'+name,
                'Inspect the original and edited reference. Report verdict PASS or FAIL, and specific visible changes.'
                +(character_stages.AGE_REVIEW_GUIDE if age_mode else '')
                +(film_style.IMAGE_REVIEW_GUIDE if style else ''),
                {'requested_change':instruction,'identity':spec.get('description',''),
                 **({'film_visual_style':style} if style else {})},provider='doubao',
                media=[{'path':p['path'],'label':'canonical identity' if p is canonical else 'previous approved image'}
                       for p in parents]+[{'path':image['path'],'label':'edited image'}],max_tokens=1500))
            actual={**image,'version':parent['version']+1,'generator':'qwen_image','prompt':text,'review':review,
                    'feedback_accepted':review.get('verdict')=='PASS','staged_parent_sha256':parent['sha256']}
            actual=character_stages.stamp_generated(agent,ident,actual,canonical)
            if age_mode:
                actual['character_age_defects']=character_stages.age_review_defects(review)
                if actual['character_age_defects']:
                    actual['feedback_accepted']=False
            if style and film_style.medium_conflicts(style, review.get('observed_medium')):
                actual['visual_style_conflict'] = {'expected':style['medium'],'observed':review['observed_medium']}
                actual['feedback_accepted'] = False
            asset_lifecycle.record_attempt(row,actual['version'],1,actual=actual)
            agent.registry.save()
            if actual.get('visual_style_conflict'):
                raise ValueError('Edited image conflicts with the declared rendering medium; original approved image remains: '+ident)
            adopt(agent,ident,actual)
        else:
            if row.get('pending_prompt') and (prompt or instruction):
                row['pending_prompt']='\n'.join(x for x in (spec.get('prompt') or spec.get('description'),prompt,instruction) if x)
                agent.registry.save()
            agent.ensure_assets(only_ids={ident},admit_required=False)
            actual=asset_lifecycle.usable_version(row)
            check(actual is not None,'No usable reference was produced for '+ident)
        cards[ident]=image_record(agent,board_hash,ident,spec,actual)
    return {'storyboard_sha256':board_hash,'images':[cards[i] for i in specs if i in cards],
            'missing_ids':[i for i in specs if i not in cards]}


def generate(agent, stage, *, project_root, screenplay=None, storyboard=None, assets=None,
             asset_ids=None, image_edits=None, prompt=''):
    """Generate a single stage. The caller provides an isolated run for this input revision."""
    check(stage in DEFAULT_PROMPTS,'Unknown production stage.')
    check(isinstance(prompt,str) and len(prompt)<=24000,'Stage direction must be text.')
    root=Path(project_root).resolve(strict=True)
    owned(agent.s.run,root)
    operation=agent.s.run/'artifacts'/'staged_input.json'
    authority={'stage':stage,'input_sha256':fingerprint({'source':agent.source,'config':agent.config,'screenplay':screenplay,
        'storyboard':storyboard,'assets':assets,'asset_ids':asset_ids,'image_edits':image_edits,'prompt':prompt})}
    with lock(agent.s.run/'staged_operation.lock',nonblocking=True):
        agent.s.check_stop()
        previous=read(operation,attempts=1)
        check(previous is None or previous==authority,'This stage run belongs to another input revision.')
        if previous is None:
            check(not agent.s.data.get('selected') and not agent.s.data.get('plan')
                  and not any((agent.s.run/'artifacts').glob('*.json')),'Stage run contains another production.')
            write(operation,authority)
        saved=read(stage_artifact(agent),attempts=1)
        if saved is not None:
            check(all(saved.get(k)==v for k,v in authority.items()) and fingerprint(saved['document'])==saved['document_sha256'],
                  'Completed stage document changed.')
            if stage=='assets':
                verified_images(saved['document'],validate('storyboard',storyboard,config=agent.config,screenplay=screenplay),root)
            return saved['document']
        if stage=='screenplay':
            if screenplay is None:
                doc=agent.develop_screenplay(prompt)
            else:
                script=validate(stage,screenplay,config=agent.config)
                doc=agent.artifact('screenplay_staged_revision',lambda:agent.models.json('screenplay/studio_revision',
                    agent.screenplay_prompt(production_board.SCRIPT_RULES+'\nRevise the supplied screenplay following the editor direction.'),
                    {'source':agent.source,'previous_screenplay':script,'editor_direction':prompt},max_tokens=20000,
                    validate=lambda value:validate(stage,value,config=agent.config)))
            doc=validate(stage,doc,config=agent.config)
            from .production_story import lock_lines, preserve_lines
            preserve_lines(doc,lock_lines(agent.source,agent.config['generation_contract']['cast']))
        else:
            script=validate('screenplay',screenplay,config=agent.config)
            if stage=='storyboard':
                doc=production_board.build(agent,script,direction=prompt,previous=storyboard)
                doc=validate(stage,doc,config=agent.config,screenplay=script)
            else:
                board=validate('storyboard',storyboard,config=agent.config,screenplay=script)
                doc=produce_images(agent,board,assets,asset_ids,image_edits or {},prompt,root)
        episode_ids=[]
        memory=getattr(agent,'memory',None)
        if memory is not None and getattr(memory,'root',None):
            for path in (memory.root/'episodes').glob('*.json'):
                entry=read(path,required=True)
                if entry.get('source_run')==str(agent.s.run):
                    episode_ids.append(entry['id'])
        agent.s.save()
        write(stage_artifact(agent),{**authority,'document':doc,'document_sha256':fingerprint(doc),
                                     'episode_ids':sorted(episode_ids)})
        agent.s.event('staged_generation_complete',stage=stage,document_sha256=fingerprint(doc))
        return doc


def preparation_ledger(root):
    """Point to original per-operation ledgers, including rejected/superseded work."""
    operations=[]
    for folder,children,_ in os.walk(root):
        stage_run=Path(folder)
        children[:]=[name for name in children if name not in
                     ('workspace','memory','media','calls','web','__pycache__','.git','artifacts')]
        path=stage_run/'artifacts'/'staged_input.json'
        if not path.is_file():
            continue
        request=read(owned(path,root),required=True)
        result=read(stage_run/'artifacts'/'staged_output.json',{},attempts=1)
        state_file=stage_run/'state.json'
        state=read(state_file,{},attempts=1)
        operations.append({'run':stage_run.relative_to(root).as_posix(),'stage':request['stage'],
            'input_sha256':request['input_sha256'],'output_sha256':result.get('document_sha256'),
            'state_sha256':sha(state_file) if state_file.is_file() else None,
            'counts':state.get('counts'),'usage':state.get('usage'),'episode_ids':result.get('episode_ids')})
        children.clear()
    return {'scope':'all staged operations recorded in this project when video production began',
            'operations':sorted(operations,key=lambda row:row['run'])}


def check_video_inputs(*,config,project_root,screenplay,storyboard,assets):
    """Preflight for Studio launch and the worker. Reads immutable inputs only."""
    root=Path(project_root).resolve(strict=True)
    script=validate('screenplay',screenplay,config=config)
    check(isinstance(storyboard,dict) and storyboard.get('staged_screenplay_sha256')==fingerprint(script),
          'Approve a storyboard developed for this exact screenplay.')
    board=validate('storyboard',storyboard,config=config,screenplay=script)
    images=verified_images(assets,board,root)
    specs=valid_asset_specs(board)
    required={i for i,s in specs.items() if s.get('kind','image')=='image'}
    check(set(images)==required,'Generate and approve each storyboard image before starting the film.')
    for ident,(_,actual) in images.items():
        check(not actual.get('character_age_defects'),'A rejected life-stage image cannot enter the film.')
        check(not actual.get('visual_style_conflict'), 'A reference with a confirmed rendering-medium conflict cannot enter the film.')
        lineage=actual.get('character_stage_generation') or {}
        parent=lineage.get('canonical_image_asset_id')
        if parent and parent!=ident:
            check(parent in images and lineage.get('parent_sha256')==images[parent][1]['sha256'],
                  'Refresh the dependent life stage after changing its canonical portrait: '+ident)
    return script,board,images


def commit_video_inputs(agent, *, project_root, screenplay, storyboard, assets):
    """Bind the approval set once before FilmAgent.run; native references/selection see these exact assets."""
    root=Path(project_root).resolve(strict=True)
    script=validate('screenplay',screenplay,config=agent.config)
    raw_board=validate('storyboard',storyboard,config=agent.config,screenplay=script)
    signature={k:fingerprint(v) for k,v in {'screenplay':script,'storyboard':raw_board,'assets':assets}.items()}
    folder=agent.s.run/'artifacts'
    intent=folder/'staged_handoff_intent.json'
    completed=folder/'staged_handoff.json'
    with lock(agent.s.run/'staged_handoff.lock',nonblocking=True):
        prior=read(intent,attempts=1)
        check(prior is None or prior==signature,'A different approval set already owns this video run.')
        result=read(completed,attempts=1)
        if result is not None:
            check(prior==signature and result.get('approved')==signature,'Staged handoff receipt changed.')
            return result
        agent.s.check_stop()
        check(not agent.s.data.get('selected') and not agent.s.data.get('candidates'),
              'Cannot install preproduction inputs after video dispatch.')
        check(prior or not agent.s.data.get('plan'),'A native plan already owns this run.')
        script,raw_board,images=check_video_inputs(config=agent.config,project_root=root,screenplay=screenplay,
                                                 storyboard=storyboard,assets=assets)
        write(intent,signature)
        board=deepcopy(raw_board)
        if content.enabled(agent.config):
            board['clips']=content.bind_events(board['clips'])
        board=character_stages.prepare_plan(board,agent.config)
        binding_contract.validate_source(board,agent.config)
        install_board(agent,board)
        for ident,(_,actual) in images.items():
            adopt(agent,ident,actual)
        write(folder/'screenplay_2.json',script)
        write(folder/'initial_plan.json',raw_board)
        result={'approved':signature,'bound_images':{i:row[1]['sha256'] for i,row in images.items()},
                'clip_count':len(board['clips'])}
        result['preparation']=preparation_ledger(root)
        agent.s.data['staged_preparation']=deepcopy(result['preparation'])
        agent.s.save()
        write(completed,result)
        agent.s.event('staged_inputs_committed',approved=signature,clip_count=result['clip_count'],
                      bound_images=result['bound_images'])
        return result
