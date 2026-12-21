"""One receipt-bound correction to a stopped, shot-specific image binding."""
import json
import os
from pathlib import Path

from .explicit_recovery import digest, permission
from .storage import Pending, read, sha, write

VERSION = 'one_held_state_binding_correction'
GUIDED = 'one_shape_guided_held_state_correction'


def _fail(message):
    raise Pending(message, status='needs_asset_repair')


def _guided_parent(run, root, approval, original_manifest):
    prior = approval.get('exhausted_correction') or {}
    permit_sha = prior.get('permission_sha256','')
    if len(permit_sha)!=64 or any(c not in '0123456789abcdef' for c in permit_sha):
        _fail('Shape-guided correction is missing its exact prior receipt')
    folder = root/'recovery_bindings'/permit_sha
    claim = read(folder/'claim.json', {})
    receipt = read(folder/'manifest.json', {})
    if (claim.get('permission_sha256')!=permit_sha or claim.get('version')!=VERSION
            or receipt.get('accepted') is not False
            or claim.get('original_manifest_sha256')!=original_manifest
            or sha(folder/'claim.json')!=prior.get('claim_sha256')
            or sha(folder/'manifest.json')!=prior.get('result_sha256')):
        _fail('Shape-guided correction must retain the already consumed correction')
    image = Path(receipt['selected']['path']).resolve()
    if (run not in image.parents or sha(image)!=receipt['selected']['sha256']
            or sha(image.parent/'request.json')!=prior.get('physical_request_sha256')
            or sha(image.parent/'submitted.json')!=prior.get('physical_submission_sha256')):
        _fail('The prior corrective worker evidence differs')
    guide = approval.get('object_shape_reference') or {}
    src = Path(guide.get('path','')).resolve()
    if (src.parent != (root/'held_object_guides').resolve() or not src.is_file()
            or sha(src)!=guide.get('sha256') or not guide.get('observed_shape')):
        _fail('The distinct held-object shape guide is missing or changed')
    return {'path':str(src),'sha256':guide['sha256']}


def repair(agent, asset, rule, root, clip, plan, record, cache):
    approval = permission(agent.config, 'held_state_binding_repair')
    if approval is None or (approval.get('clip_id'), approval.get('asset_id')) != (clip.get('id'), asset['id']):
        return None
    from . import asset_permissions, production_assets

    agent.s.check_stop()
    run = agent.s.run.resolve()
    binding = agent.config['held_state_binding_repair']
    version = approval.get('version')
    if version not in (VERSION, GUIDED):
        _fail('Unknown held-object correction recipe')
    expected = {
        'version': version, 'run': str(run), 'clip_id': clip['id'], 'asset_id': asset['id'],
        'original_manifest_sha256': sha(record), 'source_sha256': asset['sha256'],
        'rule_sha256': digest(rule), 'additional_corrective_images': 1,
    }
    if (any(approval.get(key) != value for key, value in expected.items())
            or approval.get('user_requested_fix') is not True
            or not rule.get('holding') or cache.get('accepted') is not False):
        _fail('Held-object correction does not match the stopped binding')
    original = cache.get('attempts', [])
    if len(original) != 3 or len(approval.get('original_image_operations', [])) != 2:
        _fail('Held-object correction requires both original image operations')
    for old, operation in zip(original[1:], approval['original_image_operations']):
        source = Path(old['path']).resolve()
        folder = source.parent
        if (run not in source.parents or sha(source) != old['sha256']
                or operation != {'image_sha256': old['sha256'], 'request_sha256': sha(folder/'request.json'),
                                 'submitted_sha256': sha(folder/'submitted.json')}):
            _fail('Original rejected image operation differs from the correction receipt')
    guide = _guided_parent(run, root, approval, expected['original_manifest_sha256']) if version==GUIDED else None
    folder = root/'recovery_bindings'/binding['sha256']
    authorization = folder/'claim.json'
    receipt = folder/'manifest.json'
    folder.mkdir(parents=True, exist_ok=True)
    claim = {'original_manifest': str(record), 'permission_sha256': binding['sha256'], **expected}
    existing = read(authorization)
    if existing is None:
        # The run lock is held by the caller. An exclusive claim cannot mint a
        # new candidate if a process is restarted between here and the worker.
        with authorization.open('x') as out:
            json.dump(claim, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        agent.s.event('held_state_binding_repair_claimed', clip_id=clip['id'], asset_id=asset['id'],
                      original_attempts_retained=True)
    elif existing != claim:
        _fail('Existing held-object correction claim differs')
    result = read(receipt)
    if result is None:
        if any((run/'media/videos').glob(clip['id']+'_take_*/request.json')):
            _fail('A rendered take already owns this held-object binding')
        asset_permissions.assert_generation_allowed(agent.config, agent.s, asset, asset)
        parents, framing = production_assets._edit_framing(agent, asset, rule, clip, plan)
        if guide:
            parents = [parents[0], guide]
        prompt = production_assets._repair_prompt(rule, framing, original[-1]['review'], object_reference=len(parents)>1)
        if guide:
            prompt += (' <image1> is the photograph to edit. <image2> is a shape illustration only. '
                       'Transfer the thin exposed seed chamber, scalloped eaten edges and almost entirely removed flesh, '
                       'at natural finger scale. Render it photographically, with one hand visibly holding it. '
                       'Do not copy the illustration background or convert it into a whole or halved pear.')
        tag = binding['sha256']
        image = agent.media.image('held_state_recovery_'+tag[:22], prompt, parents=parents, seed=int(tag[:7],16))
        if any(image['sha256']==item['sha256'] for item in original):
            _fail('Corrective held-object image repeats a rejected image')
        edited = {**asset, 'path': image['path'], 'sha256': image['sha256']}
        facts = production_assets._inventory(agent, edited, root)['facts']
        review = production_assets._conform(agent, edited, asset, rule, facts)
        result = {**claim, 'accepted': review['verdict']=='accept', 'review': review, 'facts': facts,
                  'selected': {'path': edited['path'], 'sha256': edited['sha256']}}
        write(receipt, result)
        agent.s.event('held_state_binding_repair_reviewed', clip_id=clip['id'], asset_id=asset['id'],
                      accepted=result['accepted'], image_sha256=edited['sha256'])
    if any(result.get(key) != value for key, value in claim.items()):
        _fail('Existing held-object correction result differs from its authorization')
    if not result['accepted']:
        _fail('Corrective held-object image remains unverified: '+str(result['review']['violations']))
    image = result['selected']
    if sha(image['path']) != image['sha256']:
        _fail('Verified corrective held-object image changed on disk')
    return production_assets._with_state(asset, image, asset, result['facts'], receipt)
