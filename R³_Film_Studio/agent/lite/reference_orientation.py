"""An opt-in deterministic orientation correction for frontal single-person wardrobe references."""
import os
import re
from PIL import Image, ImageOps

from .storage import Pending, key, read, sha, write


def wrist_target(rule):
    if set(rule)-{'present','empty_hands'}:
        return None
    values=rule.get('present') or []
    targets=[re.search(r'\b(?:wristband|bracelet)\b.*?\b(left|right) wrist\b',v,re.I) for v in values]
    sides=[m[1].lower() for m in targets if m]
    return sides[0] if len(sides)==1 else None


def attempt(agent, asset, rule, root, failed):
    from . import production_assets as pa
    side=wrist_target(rule)
    if not side or not asset.get('character_stage_authority') or not failed.get('attempts'):
        return None
    source=failed['attempts'][-1]
    facts=source['facts']
    if (len(facts.get('people',[]))!=1 or not re.search(r'front|straight.on',facts['view'],re.I) or
            not re.search(r'left|right',str(source['review']['violations']),re.I)):
        return None
    other='right' if side=='left' else 'left'
    if not re.search(r'\b'+other+r' wrist\b',source['review']['evidence'],re.I):
        return None
    if sha(source['path'])!=source['sha256'] or sha(asset['path'])!=asset['sha256']:
        raise Pending('Portrait changed before orientation correction',status='needs_asset_repair')
    folder=root/'orientation_bindings'/key(['anatomical_wrist_flip',asset['sha256'],source['sha256'],rule])
    record=folder/'manifest.json'
    result=read(record,attempts=1)
    if result is None:
        folder.mkdir(exist_ok=True,parents=True)
        output=folder/'orientation.png'
        with Image.open(source['path']) as original:
            tmp=folder/'orientation.part.png'
            ImageOps.mirror(original).save(tmp)
            os.replace(tmp,output)
        image={**asset,'path':str(output),'sha256':sha(output)}
        observed=pa._inventory(agent,image,root)['facts']
        state=pa._conform(agent,image,asset,rule,observed)
        decision=None
        if state['verdict']=='accept':
            def valid(v):
                keys=('solo_frontal','same_identity','portrait_usable','markings_preserved','readable_text_reversed')
                if any(type(v.get(k))!=bool for k in keys) or v.get('wearer_side') not in ('left','right','unclear') or not isinstance(v.get('evidence'),str) or not v['evidence'].strip():
                    raise ValueError('Missing independent orientation check')
                return v
            decision=agent.models.json('production/oriented_portrait/'+image['sha256']+'/'+side,
                'First image is a candidate identity/wardrobe reference, second its authorized source portrait. '
                'Inspect actual images. Locate the medical band or bracelet anatomically. For a person facing the camera '
                'their own left is generally on the viewer right, but trace the forearm to the correct shoulder. '
                'Check the person, facial landmarks, distinguishing asymmetric marks, costume, anatomy and physically readable text. '
                'Reject an obviously reversed readable label or changed distinctive marking. A tiny unreadable anonymous band label '
                'is not evidence of a reversed word. Return {solo_frontal:bool,same_identity:bool,portrait_usable:bool,'
                'markings_preserved:bool,readable_text_reversed:bool,wearer_side:"left|right|unclear",evidence:string}.',
                {'required':rule},provider='doubao',media=[{'path':str(output),'label':'Candidate to inspect'},
                {'path':asset['path'],'label':'Authorized portrait for identity and costume'}],validate=valid,max_tokens=1300)
        accepted=(decision is not None and decision['wearer_side']==side and not decision['readable_text_reversed']
                  and all(decision[k] for k in ('solo_frontal','same_identity','portrait_usable','markings_preserved')))
        result={'asset_id':asset['id'],'source_sha256':asset['sha256'],'source_path':asset['path'],'rule':rule,'accepted':accepted,
                'operation':'horizontal_mirror_of_retained_single_portrait','parent_sha256':source['sha256'],
                'parent_path':source['path'],'candidate':{'path':str(output),'sha256':image['sha256']},
                'facts':observed,'review':state,'orientation_review':decision}
        if accepted:
            result['selected']=result['candidate']
        write(record,result)
    if not result['accepted']:
        return None
    image=result['selected']
    if sha(image['path'])!=image['sha256'] or result['source_sha256']!=asset['sha256'] or result['rule']!=rule:
        raise Pending('Oriented reference no longer matches receipt',status='needs_asset_repair')
    return pa._with_state(asset,image,asset,result['facts'],record)
