"""A manual crop proves coordinates, not suitability for a particular role."""
from copy import deepcopy
import re
from pathlib import Path
from . import asset_lifecycle as al, film_style, prompts, portrait_scope
from .storage import Pending, sha


def reconcile(agent, ident, row):
    if not (agent.config.get('director_handoff') and agent.config.get('studio_sound_design')
            and agent.feedback_enabled and not row.get('pending_prompt')):
        return
    spec=row.get('spec',{})
    if spec.get('role')!='character' or not row.get('versions'):return
    image=row['versions'][-1]
    if ((image.get('identity_only') or {}).get('scope')=='identity_only_accessory_shade'
            and not portrait_scope.shade_unlocked(agent,ident)):
        raise Pending('Unresolved locked accessory: '+ident,status='needs_asset_repair')
    if ((image.get('identity_only') or {}).get('scope')==portrait_scope._SCOPE
            and not portrait_scope.side_unlocked(agent,ident,spec)):
        raise Pending('Locked accessory position requires review: '+ident,status='needs_asset_repair')
    evidence=image.get('review') or {}
    if not (image.get('kind')=='image' and evidence.get('origin')=='operator_reference_framing'
            and evidence.get('decision')=='review_crop'):return
    if image.get('visual_style_conflict') or image.get('character_age_defects'):return
    path=Path(image.get('path',''))
    if (not path.is_file() or sha(path)!=image.get('sha256') or
            not re.fullmatch('[0-9a-f]{64}',str(evidence.get('source_sha256','')))):
        raise Pending('Unverified staged crop '+ident,status='needs_asset_repair')
    target=al.review_target(spec,agent.config)
    prompt=prompts.ASSET_FEEDBACK+'\nReview the actual cropped image. Describe the visible person, age, costume, held objects and style in observed_events. Do not infer cropped-out evidence.'
    if portrait_scope.eligible(spec,agent.config):prompt+=portrait_scope.GUIDE
    style=film_style.for_agent(agent)
    if style:
        prompt+=film_style.IMAGE_REVIEW_GUIDE
        target={**target,'film_visual_style':style}
    from .binding_contract import digest
    key=digest([target,image['sha256'],evidence,prompt])
    review=agent.artifact('crop_review_'+key,lambda:agent.models.json(
        'asset/'+ident+'/crop_review_'+key,prompt,{'requested_asset':target,'modality':'image'},
        provider='doubao',media=[{'path':str(path),'label':'Actual retained crop'}],max_tokens=3500))
    review=al.normalize_static_image_review(review)
    trial={**deepcopy(image),'review':review,'crop_origin':deepcopy(evidence),
           'feedback_accepted':review.get('decision')=='accept' and bool(review.get('reason'))
                 and bool(review.get('observed_events') or al.static_image_evidence(review))}
    if not al.accepted_character_version(trial) or sha(path)!=image['sha256']:
        raise Pending('Retained crop has no accepted identity review: '+ident,status='needs_asset_repair')
    row['versions'][-1]=trial
    agent.s.save()
    agent.s.event('retained_crop_reviewed',asset=ident,image_sha256=image['sha256'],review_key=key)
