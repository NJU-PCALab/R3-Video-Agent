"""Production prompts, approved character turnarounds and shot-specific views."""
import re
from pathlib import Path

from . import asset_permissions, film_style
from .storage import VIDEO_MAX_SECONDS, Pending, key, read, sha, write

PROFILE = 'short_drama_studio'
CHARACTER = ('front', 'profile', 'back', 'face')
SET = ('wide', 'reverse', 'side', 'detail')
SCENE_ROLES = {'scene', 'location', 'set', 'setting', 'environment', 'background'}

WRITING = """
短剧编排指导：从正在发生的具体矛盾或一个可见的反常细节切入。让人物想要的东西、当下障碍和失去的代价尽早可见。
每场推进一个选择及其后果。可以让观众先于人物看到线索，也可以让后来的一件事改变同一道具原来的含义。
用行动、沉默、被打断的一句话承接情绪。剪掉复述已见信息的解释，让关键选择有一拍被看见。类型和原故事决定节奏；
不要另加反派、倒计时或为了反转而反转。编辑应指出哪一场可删除而无损因果，以及哪些伏笔缺回收。沿用原输出结构。
"""
STAGING = """
分镜指导：先定位人物、道具、门和视线轴；观众该知道新信息时再切。可用动作→物件细节→对方反应，
也可一镜拍完有张力的交涉；避免把每句对白机械切成正反打。后续切点延续上镜动作、目光和道具状态。
每个常用地点定义一个可复用的 image 资产，role 为 scene，描述固定出入口、光源和显眼物件，
在该地镜头的 asset_ids 中引用。多人同框如需分别指定视角，可添加 reference_views 映射：人物资产 ID 对 front/profile/back/face，场景资产 ID 对 wide/reverse/side/detail。镜头的 render_spec.camera 用英语点明构图、相对角度以及观看对象。
保持所有原有必填字段与声音规则。音乐由后期另行创作。
"""


def active(config):
    return config.get('drama_profile') == PROFILE


def kind_of(asset, config):
    if asset.get('kind') != 'image':
        return None
    ids = {r.get('image_asset_id') for r in config.get('generation_contract', {}).get('cast', {}).values()}
    if asset.get('id') in ids or asset.get('character_stage_authority') or asset.get('character_stage') or asset.get('role') in ('character', 'character_image', 'portrait'):
        return 'character'
    if str(asset.get('role', '')).lower() in SCENE_ROLES:
        return 'set'
    return None


def choose_view(kind, camera):
    camera = str(camera).lower()
    if camera in (CHARACTER if kind == 'character' else SET):
        return camera
    if kind == 'character':
        for view, terms in (('back', r'from behind|rear view|back view|背影|背面'),
                            ('profile', r'profile|side.on|side view|侧面|侧脸'),
                            ('face', r'close.up|tight on|portrait|特写|近景')):
            if re.search(terms, camera):
                return view
        return 'front'
    for view, terms in (('reverse', r'reverse|countershot|反打|反向'),
                        ('detail', r'insert|detail|特写物|物件特写'),
                        ('side', r'lateral|side view|side.on|侧面|侧向')):
        if re.search(terms, camera):
            return view
    return 'wide'


def shot_view(kind, direction):
    """Use an explicit set angle in the opening when the camera field only frames the actors."""
    camera = direction.get('camera', '')
    view = choose_view(kind, camera)
    if kind != 'set' or view != 'wide' or re.search(r'\bestablishing\b|\boriginal (?:angle|view)\b|原机位', camera, re.I):
        return view
    opening = direction.get('opening', '')
    for phrase in re.split(r'[.;，。；]', opening):
        if (re.search(r'\breverse[ -](?:angle|shot|view)\b|\bcounter[ -]?shot\b|反打|反向机位', phrase, re.I)
                and not re.search(r'\b(?:not|no|avoid|without)\b|不(?:用|要|采用)|避免', phrase, re.I)):
            return 'reverse'
    return view


def panel_files(sheet, folder, views):
    from PIL import Image
    result = {}
    with Image.open(sheet) as image:
        image = image.convert('RGB')
        width, height = image.size
        if min(width, height) < 256:
            raise ValueError('View sheet too small')
        for index, view in enumerate(views):
            col, row = index % 2, index // 2
            panel = image.crop((col * width // 2, row * height // 2,
                                (col + 1) * width // 2, (row + 1) * height // 2))
            path = folder / (view + '.png')
            tmp = folder / (view + '.part.png')
            panel.save(tmp)
            tmp.replace(path)
            result[view] = {'path': str(path), 'sha256': sha(path)}
    return result


def bind(agent, asset, kind, view):
    identity = key([PROFILE, asset['id'], asset['sha256'], kind])
    folder = agent.s.run / 'media' / 'view_sets' / identity
    saved = read(folder / 'manifest.json', attempts=1)
    if saved is None:
        asset_permissions.assert_generation_allowed(agent.config, agent.s, asset, asset)
        if sha(asset['path']) != asset['sha256']:
            raise Pending('View source changed before image edit', status='needs_asset_repair')
        views = CHARACTER if kind == 'character' else SET
        task = ('One identical person and outfit from the parent. Upper left full body front, upper right full body in true side profile, '
                'lower left full body from behind, lower right tight frontal face. Neutral plain background.'
                if kind == 'character' else
                'One identical empty set, layout, materials, daylight and fixed landmarks. Upper left wide establishing shot, '
                'upper right reverse angle looking toward the original camera, lower left side view, lower right insert of the key fixed landmark.')
        instruction = ('Create a precise 2 by 2 photographic reference sheet with four equal rectangular pictures. '
                       'Fill each quadrant edge to edge, straight center divisions, no margins, text, captions or lines. ' + task +
                       ' Natural skin and material texture, restrained contrast, no illustrative treatment.')
        name = 'views_' + identity
        sheet = agent.media.image(name, film_style.image_request_prompt(agent, name, instruction),
                                  parents=[asset], seed=12919)
        folder.mkdir(parents=True, exist_ok=True)
        panels = panel_files(sheet['path'], folder, views)
        style = film_style.for_agent(agent)
        style_guide = (' Return observed_medium_by_view mapping each view name to '
                       '2d, 3d, clay, stop_motion, graphic, live_action, mixed or unknown, '
                       'based on the actual panel.' if style else '')
        review = agent.artifact('view_review_' + identity, lambda: agent.advisory('views/' + identity + '/review',
            'Compare every panel against the canonical source. Return {"usable": ["view name"], "reason":"specific observations"}. '
            'Include only panels showing the indicated angle with a single intact composition, same identity and costume '
            'or same set layout, no split across neighboring cells, no strong rendering artifacts.' + style_guide,
            {'kind': kind, 'expected_angles': list(views),
             **({'film_visual_style':style} if style else {})}, provider='doubao', max_tokens=1400,
            media=[{'path': asset['path'], 'label': 'Canonical source'}] +
                  [{'path': panels[v]['path'], 'label': v} for v in views]))
        accepted = review.get('usable', [])
        observed = review.get('observed_medium_by_view')
        observed = observed if isinstance(observed, dict) else {}
        usable = [v for v in views if isinstance(accepted, list) and v in accepted
                  and not film_style.medium_conflicts(style, observed.get(v))]
        saved = {'id': asset['id'], 'canonical_sha256': asset['sha256'], 'sheet': sheet,
                 'panels': panels, 'usable': usable, 'review': review}
        write(folder / 'manifest.json', saved)
    if saved['canonical_sha256'] != asset['sha256'] or saved['id'] != asset['id']:
        raise Pending('View cache belongs to another reference', status='needs_asset_repair')
    if view not in saved['usable']:
        return {**asset, 'requested_view': view, 'view_fallback': 'canonical', 'view_manifest': str(folder/'manifest.json')}
    panel = saved['panels'][view]
    if sha(panel['path']) != panel['sha256']:
        raise Pending('Accepted view changed after review', status='needs_asset_repair')
    authority = asset.get('character_stage_authority')
    linked = {}
    if authority:
        if authority.get('sha256') != asset['sha256'] or saved['canonical_sha256'] != asset['sha256']:
            raise Pending('View does not descend from the authorized stage', status='needs_asset_repair')
        linked['character_stage_authority'] = {**authority, 'sha256':panel['sha256'],
                                               'parent_view_sha256':asset['sha256'], 'selected_view':view}
    return {**asset, **linked, **panel, 'reference_view': view, 'canonical_image_sha256': asset['sha256'],
            'view_manifest': str(folder/'manifest.json')}


def shot_views(agent, references, clip, plan):
    if not active(agent.config):
        return references
    from .shot_policy import execution_direction
    direction = execution_direction(clip, plan) or {}
    if not direction.get('camera'):
        legacy = plan.get('shot_design') or clip.get('shot_design') or {}
        direction = {**direction, 'camera': legacy.get('camera', '')}
    directions = plan.get('reference_views')
    if not isinstance(directions, dict):
        revised = (clip.get('_replan_direction') or clip.get('_replan_endpoints')
                   or (plan.get('render_spec') and plan.get('render_spec') != clip.get('render_spec')))
        directions = {} if revised else clip.get('reference_views', {})
    result = []
    for asset in references:
        kind = kind_of(asset, agent.config)
        if kind:
            view = directions.get(asset['id']) if isinstance(directions, dict) else None
            if view not in (CHARACTER if kind == 'character' else SET):
                view = shot_view(kind, direction)
            if kind == 'character' and agent.config.get('production_assets_enabled'):
                from . import production_assets
                setup = production_assets.shoulder_setup(clip, plan, asset['id'], agent.config)
                if setup:
                    prior = bind(agent, asset, kind, view)
                    rule = production_assets.requirements(clip)[0][asset['id']]
                    record = production_assets.binding_record(agent.s.run/'media/production_assets', asset['id'], prior['sha256'], rule)
                    # Preserve spent edits from older runs. Every old image is rechecked under the physical rule.
                    asset = prior if record.is_file() else bind(agent, asset, kind, 'back')
                    result.append(asset)
                    continue
            requested = directions.get(asset['id']) if isinstance(directions,dict) else None
            if (agent.config.get('production_assets_enabled') and isinstance(requested,str)
                    and requested not in (CHARACTER if kind=='character' else SET)):
                preferred = choose_view(kind,requested)
                if preferred != view:
                    prior=bind(agent,asset,kind,view)
                    from . import production_assets
                    rules,_,absent=production_assets.requirements(clip)
                    rule=rules.get(asset['id'],{'absent':absent} if absent else {})
                    record=production_assets.binding_record(agent.s.run/'media/production_assets',asset['id'],prior['sha256'],rule)
                    if record.is_file():
                        result.append(prior)
                        continue
                    view=preferred
            if kind == 'character' and view == 'front' and not requested and agent.config.get('director_handoff'):
                from . import production_assets
                options = agent.config.get('industrial_production') or {}
                locked = set(options.get('locked_asset_views',())) | set(options.get('locked_asset_states',()))
                rules, _, absent = production_assets.requirements(clip)
                if (not absent and asset['id'] not in rules and asset['id'] not in locked
                        and not asset.get('shot_camera_requirement') and not asset.get('wardrobe_continuity_change')
                        and not re.search(r'\b(?:wide|long shot|full[ -]?(?:length|body|shot)|head to toe|from behind|establishing)\b',
                                          direction.get('camera',''),re.I)):
                    view = 'face'
            asset = bind(agent, asset, kind, view)
        result.append(asset)
    return result


def turnaround_references(agent, references, clip):
    """Use the approved whole sheet only in a multi-angle shot of one character."""
    options = agent.config.get('industrial_production') or {}
    segments = clip.get('camera_segments') or []
    if not active(agent.config) or not options.get('character_turnaround_refs') or len(segments) < 2:
        return references
    from . import production_assets, production_camera
    if production_camera.route(clip, agent.config) == 'fl2va' or any(r.get('frame_index') is not None for r in references):
        return references
    characters = [r for r in references if kind_of(r, agent.config) == 'character']
    roles = clip.get('visible_roles') or []
    if len(characters) != 1 or len(roles) != 1:
        return references
    actor = characters[0]
    if agent.config.get('director_handoff') and (actor.get('reference_view') == 'face' or clip.get('dialogue')):
        return references
    ident = actor['id']
    if (ident in options.get('locked_asset_views', ()) or actor.get('wardrobe_continuity_change')
            or actor.get('shot_camera_requirement') or actor.get('character_stage_authority', {}).get('parent_state_sha256')
            or not actor.get('view_manifest')):
        return references
    rules, _, globally_absent = production_assets.requirements(clip)
    views = {shot_view('character', part) for part in segments if part.get('visible_roles') == roles}
    if globally_absent or rules.get(ident) or len(views) < 2:
        return references
    run = agent.s.run.resolve()
    manifest = Path(actor['view_manifest']).resolve()
    if manifest.parent.parent != run/'media'/'view_sets':
        return references
    board = read(manifest, attempts=1)
    if not board or board.get('id') != ident or set(board.get('usable', [])) != set(CHARACTER):
        return references
    canonical = board.get('canonical_sha256')
    panels = board.get('panels', {})
    if (not canonical or actor.get('canonical_image_sha256') != canonical or set(panels) != set(CHARACTER)
            or actor['sha256'] not in {panel.get('sha256') for panel in panels.values()}):
        return references
    sheet = board.get('sheet') or {}
    def verified(item):
        path = Path(item.get('path', '')).resolve()
        return run in path.parents and path.is_file() and sha(path) == item.get('sha256')
    if not verified(sheet) or not all(verified(panel) for panel in panels.values()):
        return references
    authority = actor.get('character_stage_authority')
    if authority and (authority.get('sha256') != actor['sha256'] or authority.get('parent_view_sha256') != canonical):
        return references
    # The whole board depicts repeated views of one person. Per-panel inventory
    # still belongs to the inspected single view and must not describe the board.
    bound = {k: value for k, value in actor.items() if k not in
             ('production_asset_state', 'visual_state_description', 'asset_state_source_sha256', 'native_worker')}
    bound.update(path=str(Path(sheet['path']).resolve()), sha256=sheet['sha256'], reference_view='turnaround',
                 turnaround_reference={'manifest': str(manifest), 'panel_sha256': actor['sha256'],
                                       'panel_observation': actor.get('production_asset_state')})
    if authority:
        bound['character_stage_authority'] = {**authority, 'sha256': sheet['sha256'], 'selected_view': 'turnaround'}
    return [bound if r is actor else r for r in references]


def validate_role_policy(config):
    if not active(config):
        return
    policy = config.get('character_reference_policy', {})
    cast = config.get('generation_contract', {}).get('cast', {})
    for key_name in ('stable_single_stage_roles', 'first_stage_from_bound_image_roles'):
        roles = policy.get(key_name, [])
        if (not isinstance(roles, list) or not all(isinstance(r,str) and r in cast for r in roles)
                or len(set(roles)) != len(roles)):
            raise Pending('Role policy '+key_name+' must refer to this story cast', status='needs_configuration')
    modes = policy.get('role_transition_modes', {})
    if not isinstance(modes,dict) or any(r not in cast or m not in ('chronological_age','reversible_appearance') for r,m in modes.items()):
        raise Pending('Transition modes must refer to this story cast and a supported mode', status='needs_configuration')


def shot_budget(config):
    import math
    target = config.get('target_seconds', 160)
    minimum = config.get('task_contract', {}).get('min_seconds', target)
    return (f'Produce individual 4–{VIDEO_MAX_SECONDS} second H3 clips. Each scene may require several shots. '
            f'The target is {target:g} seconds; plan about {round(target/7)} shots. '
            f'Even at {VIDEO_MAX_SECONDS} seconds each, fewer than {math.ceil(minimum/VIDEO_MAX_SECONDS)} shots cannot meet the minimum. '
            'Varied shorter shots require more rows. Sum actual admitted seconds before returning; '
            'do not enter full scene durations in individual shot rows.')


def planning_duration_issues(config, clips, normal_issues):
    """Short-film editorial check before asset generation; never pads real media."""
    if normal_issues or not active(config):
        return normal_issues
    minimum = config.get('task_contract', {}).get('min_seconds')
    planned = sum(c['seconds'] for c in clips)
    if isinstance(minimum,(int,float)) and planned < minimum:
        return [{'kind':'storyboard_below_requested_minimum','planned_seconds':planned,'minimum_seconds':minimum,
                 'instruction':shot_budget(config)}]
    return []
