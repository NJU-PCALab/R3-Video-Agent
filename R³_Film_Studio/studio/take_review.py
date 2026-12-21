"""Human take choice at the pinned Agent's commit boundary, only in an opted-in worker."""
from collections import Counter
import hashlib
import re
import time

import production as studio

CLIP = re.compile(r'clip_[0-9]{1,5}')
SET_ID = re.compile(r'[a-f0-9]{32}')
FILES = (('path','sha256','viewing.mp4'), ('source_path','source_sha256','native.mp4'),
         ('audio_path','audio_sha256','native_audio.wav'))


def severe(quality):
    result = Counter()
    known_targets = set()
    for issue in quality.get('unresolved_findings',[]):
        finding = issue.get('finding') or {}
        severity = issue.get('severity',finding.get('severity'))
        category = issue.get('category') or finding.get('category') or 'other'
        if severity in ('major','critical'):
            # Several observer windows may report the same defect on one canonical line.
            line=issue.get('source_script_index')
            target=(severity,category,line,issue.get('expected_canonical_voice_asset_id'))
            if type(line) is int:
                if target in known_targets:
                    continue
                known_targets.add(target)
            result[target] += 1
    return result


def compatible(quality, reference):
    """Never introduce a new serious defect or downgrade the pipeline's acceptance conditions."""
    for flag in ('ok','complete','content_release_eligible'):
        if reference.get(flag) and not quality.get(flag):
            return False
    if not reference.get('protocol_gaps') and quality.get('protocol_gaps'):
        return False
    return not (severe(quality) - severe(reference))


def same_target(candidate,best):
    if candidate.get('plan_revision')!=best.get('plan_revision'):
        return False
    clip,reference=candidate['source_clip'],best['source_clip']
    for field in ('id','event_id','scene_id','line_ids','dialogue','entry_state','exit_state','character_stage_bindings','visible_roles'):
        if clip.get(field)!=reference.get(field):
            return False
    # Preserve the film's frame and channel budget exactly, even with untrimmed speech tails.
    for field in ('frames','fps','width','height','audio_streams','video_streams'):
        if candidate['receipt'].get(field)!=best['receipt'].get(field):
            return False
    return True


def location(run,clip,take,name):
    if not CLIP.fullmatch(clip) or type(take) is not int or not 1<=take<=99:
        raise ValueError('候选编号无效。')
    candidate=run/'media'/'videos'/f'{clip}_take_{take}'/name
    if candidate.resolve(strict=True)!=candidate or not candidate.is_file():
        raise ValueError('候选素材不可用。')
    return candidate


def verify_receipt(run,clip,candidate):
    receipt=candidate['receipt']
    ids={}
    for field,digest,name in FILES:
        path=location(run,clip,candidate['take'],name)
        if str(path)!=receipt.get(field) or not re.fullmatch(r'[a-f0-9]{64}',str(receipt.get(digest,''))):
            raise ValueError('候选素材回执不匹配。')
        sha=hashlib.sha256()
        st=path.stat()
        signature=[st.st_ino,st.st_size,st.st_mtime_ns]
        with path.open('rb') as handle:
            for block in iter(lambda:handle.read(1024*1024),b''):
                sha.update(block)
        if sha.hexdigest()!=receipt[digest]:
            raise ValueError('候选素材与评审回执不匹配。')
        st=path.stat()
        if signature!=[st.st_ino,st.st_size,st.st_mtime_ns]:
            raise ValueError('候选素材在核验时发生变化。')
        ids[name]=[sha.hexdigest(),*signature]
    return ids


def public_offer(work):
    key=studio.read(work/'take_offer.json',{}).get('set_id','')
    if not SET_ID.fullmatch(key):
        return None
    slot=work/'take_choices'/key
    offer=studio.read(slot/'offer.json',{})
    if not offer:
        return None
    verdict=studio.read(slot/'decision.json',{})
    rows=[{k:v for k,v in row.items() if k not in ('files','review_hash')} for row in offer['takes']]
    return {'set_id':key,'clip':offer['clip'],'recommended':offer['recommended'],
            'takes':rows,'choice':verdict.get('take')}


def slot_for(work,key):
    if not isinstance(key,str) or not SET_ID.fullmatch(key):
        raise ValueError('候选组标识无效。')
    return work/'take_choices'/key


def preserved(run,offer,row,name):
    path=location(run,offer['clip'],row['take'],name)
    st=path.stat()
    if row['files'][name][1:] != [st.st_ino,st.st_size,st.st_mtime_ns]:
        raise ValueError('候选素材已变更，请重新核查回执。')
    return path


def preview(work,run,key,take):
    if type(take) is not int:
        raise KeyError('候选编号无效。')
    offer=studio.read(slot_for(work,key)/'offer.json',{})
    row=next((r for r in offer.get('takes',[]) if r['take']==take),None)
    if not row:
        raise KeyError('找不到这条候选素材。')
    return preserved(run,offer,row,'viewing.mp4')


def vote(work,run,key,take):
    """Caller holds control.lock. Repeated identical requests return their original receipt."""
    slot=slot_for(work,key)
    if type(take) is not int:
        raise ValueError('候选编号无效。')
    previous=studio.read(slot/'decision.json')
    if previous:
        if previous['take']!=take:
            raise RuntimeError('此组候选已有导演选择。')
        return
    current=public_offer(work)
    if not current or current['set_id']!=key:
        raise RuntimeError('此组候选已过期。')
    offer=studio.read(slot/'offer.json')
    row=next((r for r in offer['takes'] if r['take']==take and r['eligible']),None)
    if not row:
        raise ValueError('此候选不满足本次选片条件。')
    for _,_,name in FILES:
        preserved(run,offer,row,name)
    studio.write(slot/'decision.json',{'origin':'studio_director','clip':offer['clip'],'set_id':key,'take':take,
             'recommended':offer['recommended'],'selected_at':time.time(),'view_sha256':row['files']['viewing.mp4'][0],
             'native_sha256':row['files']['native.mp4'][0],'audio_sha256':row['files']['native_audio.wav'][0],
             'review_sha256':row['review_hash']})


def select(work,run,candidates,best,quality,gate,check_stop):
    if len(candidates)<2:
        return best
    clip=best['source_clip']['id']
    if not isinstance(clip,str) or not CLIP.fullmatch(clip):
        raise ValueError('无效片段编号。')
    rows=[]
    reference=quality(best)
    for c in candidates:
        if c.get('source_clip',{}).get('id')!=clip or not c.get('review') or not c.get('receipt'):
            raise ValueError('候选不属于同一已评审片段。')
        q=quality(c)
        issues=q.get('unresolved_findings',[])
        categories=[f.get('category') or f.get('finding',{}).get('category') for f in issues]
        rows.append({'take':c['take'],'eligible':same_target(c,best) and compatible(q,reference),'accepted':bool(q.get('ok')),
                     'issues':len(issues),'serious':sum(1 for f in issues if f.get('severity',(f.get('finding') or {}).get('severity')) in ('major','critical')),
                     'categories':sorted({k for k in categories if isinstance(k,str) and re.fullmatch(r'[A-Za-z0-9_]{1,55}',k)})[:8],
                     'review_hash':studio.fingerprint(c['review'])})
    # The native selector often accepts the first good candidate. No extra take or user wait then.
    if sum(row['eligible'] for row in rows)<2:
        return best
    checked,omitted=[],[]
    for row,c in zip(rows,candidates):
        try:
            row['files']=verify_receipt(run,clip,c)
        except (ValueError,OSError):
            if c is best:
                raise
            omitted.append(row['take'])
            continue
        checked.append(row)
    rows=checked
    if omitted:
        log=work/'take_choices'
        log.mkdir(exist_ok=True,mode=0o700)
        studio.write(log/(clip+'_unavailable.json'),{'clip':clip,'unverified_takes':omitted,'reviewed':len(candidates)})
    if sum(row['eligible'] for row in rows)<2:
        return best
    offer={'clip':clip,'recommended':best['take'],'takes':rows}
    key=studio.fingerprint(offer)[:32]
    slot=slot_for(work,key)
    with studio.locked(work/'control.lock'):
        slot.mkdir(parents=True,mode=0o700,exist_ok=True)
        if not (slot/'offer.json').exists():
            studio.write(slot/'offer.json',offer)
        studio.write(work/'take_offer.json',{'set_id':key})
    gate.wait_for_user(lambda:(slot/'decision.json').is_file(),check_stop)
    decision=studio.read(slot/'decision.json')
    row=next(r for r in rows if r['take']==decision['take'] and r['eligible'])
    for _,_,name in FILES:
        preserved(run,offer,row,name)
    return next(c for c in candidates if c['take']==row['take'])

def annotate(work,selected):
    if not selected:
        return
    key=studio.read(work/'take_offer.json',{}).get('set_id','')
    if not SET_ID.fullmatch(key):
        return
    receipt=studio.read(slot_for(work,key)/'decision.json',{})
    last=selected[-1]
    if (receipt and last.get('clip',{}).get('id')==receipt.get('clip')
            and last.get('take')==receipt.get('take') and last.get('receipt',{}).get('sha256')==receipt.get('view_sha256')):
        last['studio_selection']=receipt
        if isinstance(last.get('selection_record'),dict):
            last['selection_record']['selection_reason']='Director selected a reviewed retained take in Film Studio.'
