"""Plan linked reference views without starting a render or rewriting a shot."""
from direct import ident
from worker import fingerprint,write,load
from sources import dependencies

VIEWS={
 'cast':('portrait','full','profile','back'),
 'set':('master','reverse','cross'),
 'prop':('hero','detail'),
}
NAMES={'portrait':'肖像','full':'全身正面','profile':'全身侧面','back':'全身背面',
       'master':'全景','reverse':'反打','cross':'侧景','hero':'道具','detail':'细节'}
DIRECTIONS={
 'portrait':'将原图中的人物拍成一张平视正面肖像，从头顶到锁骨。双眼、五官、发际、耳侧清楚，眼睛平视，嘴唇自然合拢。画面只保留这个人。',
 'full':'改变原有姿势和视线，摆成标准的单人全身正面定妆照。摄影机正对躯干，脸、胸口、骨盆和两只脚尖正对相机。两眼平视镜头，鼻梁、衣领中心和腰带扣位于画面同一根垂直中线上，左右双肩同宽等高。自然直立，双手空着自然垂在身侧。完整显示头顶至鞋底和脚下小段地面，人物占画高八成。',
 'profile':'把图中同一个人转向画面左方九十度。严格正侧面全身站姿，只看到一侧眼睛、鼻尖的侧面轮廓和一边肩膀，手自然下垂，完整显示头顶和双脚。保持全身图的身高比例、衣裤、鞋和光线。',
 'back':'把原图同一人原地转身一百八十度。相机在背部正后方，画面以脊柱为对称轴，正背面全身站立，后脑正中央对准镜头，左右肩同高等宽，两只后鞋跟平行等大。只展示后脑勺、肩背和后鞋跟，双臂自然垂直，头顶脚底完整。保留服装轮廓和比例，不露侧脸。',
 'master':'在同一地点后退并适度升高相机。用大全景交代原有地面、前景、主建筑和远景，完整说明通道走向与空间关系。',
 'reverse':'拍同一地点相对机位的反打空镜。相机移动到原画面远端，转身朝原机位拍摄。近景与远景随视线反转，原来背后的空间展开。固定建筑的相对位置和材质，光线方向符合原场景。',
 'cross':'沿主通道向前走到中景，从通道一侧朝另一侧横拍该空间的中景空镜。突出原有固定标志和地面的交界，入口和路径可辨。保持与原地理关系一致的方向和光照。',
 'hero':'把原图中这一个道具完整展示在画面中心，三分之四侧面，结构和尺寸比例不变，背景简洁，人物和手都在画外。',
 'detail':'推近同一个道具的结构细节，展示材质、接缝和功能部位。保持原样、原数量、原颜色，画面只有原物，背景虚化，不出现手。'
}


def make_row(key,row,owner,view,parent):
    kind=row['kind']
    prompt=DIRECTIONS[view]
    if kind=='cast':
        prompt+=' 保持单人，脸型、年龄、头发、衣领和配饰来自参考人物。单色暖灰摄影棚背景，柔和漫射光。'
    if kind=='set':
        prompt+=' 空无一人，保持原作风格与时段，不增加角色。'
    if view=='detail' and row.get('feature'):
        prompt+=' 镜头正对'+row['feature']+'。以此为清晰焦点，拍到它的结构和与主体的连接处，让道具主体向画外延伸。'
    if row.get('design'):
        prompt+=' '+row['design']
    prompt+=' 延续参考图的美术风格。只拍一幅连贯画面，满幅无文字无标注，无分格。'
    width,height=((896,1344) if view!='portrait' else (1024,1024)) if kind=='cast' else (1344,768)
    return dict(kind=kind,of=owner,view=view,parents=[parent],
                name=row.get('name',owner)+' · '+NAMES[view],look=row['look'],
                width=width,height=height,seed=int(fingerprint([key,row['seed']])[:8],16),
                prompt=prompt)


def inventory(assets,owner):
    row=assets[owner]
    result={row.get('view'):owner}
    for key,a in assets.items():
        if a.get('of')==owner and a.get('kind')==row['kind']:
            result.setdefault(a.get('view'), key)
    return result


def kit(root,film,ids,apply=False):
    """Never replace custom designs. Repeated expansion is safe."""
    assets=dict(film['assets'])
    additions={}
    groups={}
    for owner in dict.fromkeys(ids):
        ident(owner)
        row=assets[owner]
        if 'of' in row or row['kind'] not in VIEWS:
            raise ValueError('Choose a canonical cast, set or prop ID')
        have=inventory(assets,owner)
        for view in VIEWS[row['kind']]:
            if view in have:
                continue
            key=owner+'_'+view
            if key in assets:
                raise ValueError(f'Existing ID {key}. Label its of/view or choose a unique name.')
            parent=have['full'] if view in ('profile','back') else owner
            additions[key]=assets[key]=make_row(key,row,owner,view,parent)
            have[view]=key
        groups[owner]={v:have[v] for v in VIEWS[row['kind']]}
    ordered=dependencies(assets,[k for group in groups.values() for k in group.values()])
    if apply and additions:
        save_edit(root,film,dict(film,assets=assets))
    return dict(applied=bool(apply and additions),groups=groups,added=list(additions),order=list(ordered))



def save_edit(root,film,new,*,review=None):
    import fcntl
    with (root/'.asset-review.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        if load(root/'film.json')!=film:
            raise ValueError('Project changed, run the command again')
        if review is not None:
            from inventory import observations
            if fingerprint(observations(root))!=review:
                raise ValueError('Asset review changed, run the command again')
        backup=root/'.edits'/(fingerprint(film)+'.json')
        if not backup.exists(): write(backup,film)
        write(root/'film.json',new)


def keyframe(root,film,clip_id,shot_number,key,pose,look,parents=None,apply=False):
    """Compose a still from the reviewed views on a shot. No dialogue or director prose."""
    from direct import compile_clip
    from coverage_map import direction
    from copy import deepcopy
    clip=next((c for c in film['clips'] if c['id']==clip_id), None)
    if not clip or not 1<=shot_number<=len(clip['shots']):
        raise ValueError('Choose an existing clip and one-based shot number')
    ident(key)
    assets=film['assets']
    if key in assets: raise ValueError('Use an unused frame ID')
    draft=deepcopy(clip)
    draft['pe']=True
    plan=compile_clip(film,draft)
    mapping=plan['coverage'][shot_number-1]['refs']
    available={k:owner for owner,keys in mapping.items() for k in keys}
    if not parents: parents=list(available)
    if not parents or len(set(parents))!=len(parents) or set(parents)-set(available):
        raise ValueError('Choose distinct image IDs visible in this shot')
    rows=[dict(slot=i+1,image=k,subject=available[k]) for i,k in enumerate(parents)]
    # The caller states the visible instant in image order. Never import speech or intent.
    prompt=direction(pose)+' 保留各参考图中的人物特征、服装、置景和道具设计。拍成一个完整场景，满幅、单一机位，无分格、无标签。'
    entry=dict(kind='frame',view='composition',parents=parents,look=direction(look),
        seed=int(fingerprint([key,clip['seed'],shot_number])[:8],16),prompt=prompt)
    updated=dict(film,assets=dict(assets,**{key:entry}))
    dependencies(updated['assets'],[key])
    if apply: save_edit(root,film,updated)
    return dict(clip=clip_id,shot=shot_number,id=key,inputs=rows,asset=entry,applied=apply,bound=False)
