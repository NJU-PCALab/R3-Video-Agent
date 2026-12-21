"""Carry a director's revised physical staging into shot-specific reference bindings."""
from copy import deepcopy
from .drama import SCENE_ROLES
import re

from .storage import Pending, key, read, write

LIVING = re.compile(r'\b(bab(?:y|ies)|infants?|children|child|toddler|persons?|people|woman|man|animal|cat|dog|bird)\b|婴|孩子|幼儿|小孩',re.I)


def render_text(clip):
    render = clip.get('render_spec') or {}
    return '\n'.join(render.get(k, '') for k in ('opening','action','camera','closing'))


def apply_decision(clip, decision, sources, scene_ids):
    mode = decision.get('decision')
    changes = decision.get('changes')
    if mode not in ('keep','transfer','conflict') or not isinstance(changes, list) or not str(decision.get('reason') or '').strip():
        raise ValueError('A pose decision needs a reason and a list of transfers')
    if mode != 'transfer':
        if changes:
            raise ValueError('Unexpected transfer on a keep or conflict decision')
        return deepcopy(clip)
    if not changes:
        raise ValueError('Transfer needs an explicit actor, object and destination')
    result = deepcopy(clip)
    rules = result['asset_requirements']
    direction = render_text(clip)
    seen = set()
    for change in changes:
        if not isinstance(change, dict):raise ValueError('Malformed transfer')
        actor, item, target = (change.get(k) for k in ('actor','item','target'))
        if not all(isinstance(x,str) and x for x in (actor,item,target)):
            raise ValueError('Missing actor, item or reference')
        rule = rules.get(actor) or {}
        if item not in rule.get('holding', []) or (actor,item) in seen or LIVING.search(item.replace('_',' ')) or item.startswith(('char_', 'voice_')):
            raise ValueError('Transfer must refer to one registered inanimate held item')
        seen.add((actor,item))
        position, support, empty = (change.get(k) for k in ('position_quote','support_quote','empty_hands_quote'))
        if not isinstance(position,str) or not 6<=len(position)<=250 or position not in direction:
            raise ValueError('New item position lacks an exact shot-direction quote')
        if not isinstance(support,str) or len(support)<4 or not any(support in row for row in sources):
            raise ValueError('Transfer lacks an independent source or observation quote')
        if not isinstance(empty,str) or (empty and (empty not in direction or not re.search(r'\b(open|free|empty)\b',empty,re.I))):
            raise ValueError('Empty hands need exact evidence')
        where = change.get('destination')
        if not ((where=='worn' and target==actor) or (where=='on_set' and target in scene_ids and target in clip['asset_ids'])):
            raise ValueError('Transfer destination must already belong to this shot')
        rule['holding'] = [v for v in rule['holding'] if v != item]
        if not rule['holding']:
            del rule['holding']
        elif empty:
            raise ValueError('Other held items prevent empty hands')
        if empty:rule['empty_hands']=True
        rule['absent'] = list(dict.fromkeys([*rule.get('absent',[]),item+' grasped in the hands']))
        destination=rules.setdefault(target,{})
        destination['present']=list(dict.fromkeys([*destination.get('present',[]),position]))
    from .production_assets import requirements
    requirements(result)
    return result



# Relocations require three independent witnesses: a director's actual explanation,
# a literal position in the replacement shot, and the same relation in an approved
# scene or an observation of the film. Unmentioned props and off-screen people stay put.
NOUN_GROUPS = (
    (r'headphones?|headsets?|earphones?', r'耳机|耳麦'),
    (r'documents?|papers?|prescriptions?|medical reports?|diagnos(?:is|tic) sheets?', r'单据|诊断书|文件|病历|纸张|报告'),
    (r'(?:mobile |cell )?phones?', r'手机|电话'),
    (r'cassettes?|tapes?', r'录音带|磁带'),
    (r'(?:key|identity|access) ?cards?|badges?', r'工牌|门禁卡|胸牌'),
    (r'wristbands?|bracelets?|watches', r'腕带|手链|手表'),
)
SURFACE = r'(?:desk|table|counter|shelf|bench|floor|tray|worktop|keyboard)'
PLACED = r'(?:lie(?:s)?|lay|rest(?:s)?|sit(?:s)?|placed|set|put|left)(?:\s+(?:flat|still|down|open|directly))?\s+(?:on|onto|across|at)\s+(?:the |a |her |his )?'+SURFACE
WORN = r'(?:are |is )?(?:worn|secured|fastened|strapped|rest(?:s|ing)?|hang(?:s|ing)?)\s+(?:on|over|around|to)\s+(?:her |his |the )?(?:head|ears?|wrist|chest|neck)'
EMPTY = re.compile(r"(?:both |her |his |their )?hands(?:\s+(?:are|remain|resting|held|hang|hanging))*\s+(?:empty|open|free)(?:\s+at (?:his|her|their) sides)?",re.I)
RELEASE = re.compile(r"no (?:pickup|handoff|hand[- ]?over|held|causal antecedent)|hands (?:are |remain )?(?:free|empty|open)|no longer (?:carries|holds|held)|without (?:carrying|holding)",re.I)
NEG = re.compile(r"\b(?:not|never|cannot|should not|would|might|will)\b|不要|不能|并未|没有|未曾|尚未",re.I)


def quote(pattern, texts):
    for text in texts:
        for match in re.finditer(pattern,text,re.I):
            # Negation in the same phrase disqualifies it as an observed action.
            lead=re.split(r'[.;,，。；！？\n]',text[max(0,match.start()-48):match.start()])[-1]
            if not NEG.search(lead+' '+match.group()):
                return match.group()
    return ''


def local_decision(clip, reasons, sources, scene_ids):
    direction=render_text(clip)
    changes=[]
    unsupported=[]
    scenes=scene_ids.intersection(clip['asset_ids'])
    for actor,rule in clip['asset_requirements'].items():
        for item in rule.get('holding', []):
            if item.startswith(('char_', 'voice_')) or LIVING.search(item.replace('_',' ')):
                continue
            pair=next(((en,cn) for en,cn in NOUN_GROUPS if re.search(en,item,re.I) or re.search(cn,item)),None)
            if not pair:continue
            en,cn=pair
            reason=next((why for why in reversed(reasons) if RELEASE.search(why) and re.search(en,why,re.I)),None)
            if not reason:continue
            noun=r'\b(?:'+en+r')\b'
            # Bounded noun phrase gives the position of this item, never a later
            # sentence describing a different person's hands or another object.
            for where,relation in (('worn',WORN),('on_set',PLACED)):
                position=quote(noun+r'(?:\s+and\s+(?:an? |the )?(?:folded |old )?\w+)?\s+'+relation,[direction])
                if not position:continue
                if where=='on_set' and len(scenes)!=1:
                    unsupported.append(item);continue
                if where=='worn':
                    support_cn=r'(?:戴(?:着|上)?|佩戴|系着|穿戴)[^，。；！？\n]{0,14}(?:'+cn+r')'
                    site=position.split()[-1].lower()
                    if site=='neck':
                        support_cn=r'(?:'+cn+r')[^，。；！？\n]{0,18}(?:挂|戴|搁|放|搭)[^，。；！？\n]{0,6}(?:脖|颈)'
                    support_en=noun+r'[^.,;\n]{0,72}'+WORN
                    support_en=support_en.replace('(?:head|ears?|wrist|chest|neck)',re.escape(site))
                else:
                    support_cn=r'(?:'+cn+r')[^，。；！？\n]{0,17}(?:压|搁|放|拍|摊|摆|留|置)(?:在|到|于|着)?[^，。；！？\n]{0,8}(?:桌|台|架|地板|托盘)'
                    support_en=r'(?:'+noun+r'[^.,;\n]{0,32}'+PLACED+r'|(?:puts?|places?|sets?|lays?)\s+[^.,;\n]{0,26}'+noun+r'\s+on (?:the |a )?'+SURFACE+r')'
                support=quote(support_cn,sources) or quote(support_en,sources)
                if not support:
                    unsupported.append(item);continue
                empty=EMPTY.search(direction) if where=='on_set' and len(rule.get('holding',[]))==1 else None
                changes.append({'actor':actor,'item':item,'destination':where,
                    'target':actor if where=='worn' else next(iter(scenes)),
                    'position_quote':position,'support_quote':support,'empty_hands_quote':empty.group() if empty else '',
                    'director_reason':reason})
                break
    if unsupported:
        return {'decision':'conflict','changes':[],'reason':'Explicit change of held state has no verified destination or independent support: '+', '.join(unsupported)}
    return {'decision':'transfer' if changes else 'keep','changes':changes,
            'reason':'Verified director relocation against revised staging and source evidence.' if changes else 'No grounded transfer.'}


def observed_support(ledger, clip_id):
    """Only observations tied to earlier footage can attest a physical state."""
    for row in ledger.get('shots', []):
        if not row.get('media_sha256') or row.get('clip_id')==clip_id:
            continue
        for e in row.get('evidence', []):
            if isinstance(e,dict) and e.get('id') and isinstance(e.get('observation'),str):
                yield e['observation']
        obs=row.get('narrative_observation') or {}
        if obs.get('status')=='observed' and isinstance(obs.get('observed_progress'),str):
            yield obs['observed_progress']


def selected_visual_events(selected, current):
    for row in selected:
        if row.get('clip',{}).get('id')==current or not row.get('receipt',{}).get('sha256'):
            continue
        vision=(row.get('review',{}).get('opinions',{}).get('visual') or {})
        for event in vision.get('observed_events',[]):
            if not isinstance(event,dict) or not isinstance(event.get('observation'),str):
                continue
            if 'previous' not in str(event.get('time_span','')).lower():
                yield event['observation']


def resolve(agent, clip):
    if not agent.config.get('production_assets_enabled') or not clip.get('_replan_direction'):
        return clip
    rules=clip.get('asset_requirements') or {}
    if not any(rule.get('holding') for rule in rules.values()):
        return clip
    run=agent.s.run
    state=agent.s.data
    scene_ids={a['id'] for a in state['plan']['assets'] if a.get('kind')=='image' and a.get('role') in SCENE_ROLES}
    script=next((read(p) for p in (run/'artifacts/screenplay_2.json',run/'artifacts/screenplay_1.json',run/'artifacts/screenplay_0.json') if p.is_file()),{})
    sources=[agent.source, *[s['action'] for s in script.get('scenes',[]) if isinstance(s.get('action'),str)]]
    sources.extend(selected_visual_events(state.get('selected',[]),clip['id']))
    sources.extend(observed_support(state.get('realized_prefix') or {},clip['id']))
    reasons = [row.get('reason','') for batch in state.get('replan_receipts', {}).values()
               for row in batch.get('receipts', []) if row.get('status')=='applied' and row.get('clip_id')==clip['id']]
    stable={'shot':clip['id'],'render':render_text(clip),'rules':rules,'scene_ids':sorted(scene_ids & set(clip['asset_ids'])),
            'screen_state':clip.get('screen_state',{}),'source_signature':key(sources),'director_reasons':reasons}
    memo=key(stable)
    record=run/'media/production_assets/restaging'/memo/'decision.json'
    proof=read(record,attempts=1)
    if proof is None:
        if state.get('candidates',{}).get(clip['id']) or any((run/'media/videos').glob(clip['id']+'_take_*/request.json')):
            return clip
        value=local_decision(clip,reasons,sources,scene_ids)
        apply_decision(clip,value,sources,scene_ids)
        proof={'stable':stable,'decision':value,'evidence_sources':sources,'changed_media':False}
        write(record,proof)
    if proof['stable']!=stable:raise Pending('Replan reference-state signature changed',status='needs_staging_alignment')
    if proof['decision']['decision']=='conflict':
        raise Pending('Revised action conflicts with a protected requirement: '+proof['decision']['reason'],status='needs_staging_alignment')
    view=apply_decision(clip,proof['decision'],proof['evidence_sources'],scene_ids)
    if proof['decision']['decision']=='transfer':
        view['production_restage']={'record':str(record),'source_requirements':rules,'decision':proof['decision']}
    return view
