"""Cross-film failure checks, separate from causal method adoption in evolve.py."""
import argparse,fcntl,json,os,re
from collections import Counter, defaultdict
from pathlib import Path
from worker import load,write,fingerprint
from direct import ident
from review import resolve
from cut import history

STORE=Path.home()/'.config/r3-film/checks'
from geometry import risks
CHECKS={
    'body_occlusion':'Inspect head-to-torso continuity, visible seating, near/far edges and hand contact during movement. Compare adjacent camera angles. Do not mistake natural cropping for a missing body.',
    'direction_leak':'Listen for spoken stage directions and unplanned languages between lines.',
    'repeat':'Listen through pauses for repeated dialogue or extra syllables.',
    'offscreen':'Check silent faces during offscreen speech.',
    'handoff':'Compare the object before contact, at transfer and in the following shot.',
    'rescue':'Check physical contact in motion, not just the final pose.',
    'diction':'Listen to the intended words in context before trusting ASR.',
    'continuity':'Compare the prior end state to the first frame. A trace of a past action must not replay its cause.',
    'prop_state':'Check object identity, condition, owner and hand before/after contact. Look for resets on the next cut.',
    'sound_source':'Locate each sound in time and space. Check for a visible action falsely synchronized to an offscreen source.',
    'eyeline':'Track left/right and gaze across the reverse. Check foreground shoulders, duplicate faces and the return.',
    'set_return':'Check set, depth, light and cast count after a cut. A restored background can introduce a duplicate person.',
}

def mark(root,topic,keys,observation,family,registry=None):
    if topic not in CHECKS or observation not in ('observed','fixed','mixed','worse'):
        raise ValueError('Use an approved diagnostic and result')
    if len(keys)!=(1 if observation=='observed' else 2) or len({k.partition('/')[0] for k in keys})!=1:
        raise ValueError('Use one original or a before/after of the same clip')
    media=[resolve(root,key)[1]['sha256'] for key in keys]
    if len(set(media))!=len(media): raise ValueError('Need distinct media')
    config=root/'.direction/family.json'
    if config.exists() and family!=load(config)['family']:
        raise ValueError('Family must agree with the production record')
    dest=STORE if registry is None else registry
    if dest.resolve().is_relative_to(root.resolve()): raise ValueError('Private store only')
    ref=fingerprint([topic,media])
    p=dest/(ref+'.json')
    row=dict(topic=topic,result=observation,story=fingerprint(ident(family)),proof=ref)
    # Checking a completed batch must work with a read-only diagnostic library.
    if p.is_file() and load(p)==row: return ref[:12]
    dest.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (dest/'.lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if p.exists() and load(p)!=row: raise ValueError('Contradictory diagnosis; check original case')
        write(p,row)
    return ref[:12]

def sync(root,family,registry=None):
    added=[]
    for e in history(root):
        if e.get('op')!='remember' or e.get('topic') not in CHECKS or e.get('outcome') not in ('better','mixed','worse'): continue
        keys=[e['clip']+'/'+ident(t['take']) for t in e['evidence']]
        if any(resolve(root,k)[1]['sha256']!=r['sha256'] for k,r in zip(keys,e['evidence'])):
            raise ValueError('Changed case media')
        added.append(mark(root,e['topic'],keys,{'better':'fixed'}.get(e['outcome'],e['outcome']),family,registry))
    return added

# Shot-level cues select checks only. They never change a request, verdict or edit.
# Counterexamples veto an experiment, even if the preferred edit uses part of the retake.
OPTIONS={
 'prop_state':'Does the insert show the right state, owner and hand direction before the next reaction?',
 'sound_source':'Does any visible foreground motion falsely appear to cause the offscreen sound?',
 'eyeline':'Does the foreground shoulder belong on this side when the camera reverses?',
 'continuity':'Is the prior action already over when the witness sees its result?',
 'set_return':'Does the reverse preserve the established environment without introducing an extra person?',
 'diction':'Are the approved words audible both in isolation and after the join?',
 'handoff':'Can the viewer identify the same object and both owners through contact?',
 'body_occlusion':'Are limbs coherent on both sides of the support throughout the motion?',
 'offscreen':'Is the silent listener lip-syncing to the offscreen voice?',
 'rescue':'Does the result across the join match the exact moment of contact?',
}

def cues(film,c):
    """One-based shot indices, zero denotes a clip-level tag without a narrower match."""
    marks=defaultdict(set)
    assets=film.get('assets',{})
    def add(topic,i): marks[topic].add(i)
    for i,*_ in risks(film,c): add('body_occlusion',i)
    has_set=False
    for i,s in enumerate(c['shots'],1):
        text=' '.join(str(s.get(k,'')) for k in ('view','zh','cn','camera','land_on','cut_on'))
        owners=re.findall(r'@([A-Za-z0-9_-]+)',str(s.get('view','')))
        kinds=[assets.get(k,{}).get('kind') for k in owners]
        story=s.get('story') or {}
        if s.get('lines'):
            for k in ('direction_leak','repeat','diction'): add(k,i)
        if s.get('offscreen'): add('offscreen',i)
        if i>1:
            add('set_return',i)
            if has_set and 'set' not in kinds and 'cast' in kinds:
                add('missing_set',i)
        if ('cast' in kinds and 'set' in kinds and kinds.index('cast')<kinds.index('set')
                and re.search(r'close|reverse|portrait|特写|反打|近景',text,re.I)):
            add('portrait_background',i)
            add('set_return',i)
        has_set |= 'set' in kinds
        if re.search(r'knocks?\b|叩门|敲门|off[- ]?(screen|camera)|outside the frame|from (?:the )?(?:door|outside|behind)|画外|门外|远处|身后',str(s.get('fx','')),re.I):
            add('sound_source',i)
        if len(c['shots'])>1 and re.search(r'\b(?:eyeline|reverse|over.the.shoulder|looks?|glances?|gazes?|faces?|facing|turns?)[^.]{0,45}\b(?:right|left)\b|反打|过肩|望向|看向',text,re.I):
            add('eyeline',i)
        if re.search(r'\b(?:already|remains?|still (?:open|closed)|imprint|boot tread|footprints?|residue|unchanged)\b|痕迹|脚印|已经|原封|仍在',text,re.I):
            add('continuity',i)
        if re.search(r'\b(?:handoff|hands over|passes? (?:the|a|it)|receives?|transfers?|into .{0,18}(?:palm|hand))\b|递给|接过|交给|递出|交接',text,re.I):
            add('handoff',i)
        if re.search(r'\b(?:rescue[sd]?|snatch(?:es|ed)?|catch(?:es)? (?:a |the )?(?:falling|tumbling|slipping)|(?:shoe|foot|heel) (?:stops|descends)\b[^.]{0,26}\b(?:above|over|toward|onto)|descending (?:cloth )?shoe)\b|救下|捞起|踩下|险些踩|接住.{0,5}(?:落下|坠落)',text,re.I):
            add('rescue',i)
        if story.get('out') and re.search(r'\b(?:hands?|palms?|sleeves?|cuffs?)\b|递|手|袖',text,re.I):
            add('handoff',i)
        if (story.get('in') and story.get('out') and any(
                key in story['out'] and story['out'][key]!=value for key,value in story['in'].items())):
            add('prop_state',i)
        if (('prop' in kinds and (story.get('out') or re.search(r'\b(?:opens|opened|closes|closed|tears|breaks|lifts?|unwraps?|wraps?|picks? up|folds?|splits?|removes?|releases?|turns? over|ties|unties)\b|打开|合上|折断|拆|取出|系上|藏起|拿起',text,re.I)))
            or re.search(r'\b(?:folded .{0,20}strip|unwrapped|unwinds?|unwraps?|separate narrow|empty palm|unfolds?|draws? out)\b|空掌|空手|抽出|取出|解开|缠上|剪下',text,re.I)):
            add('prop_state',i)
    for topic in c.get('topics',[]):
        if topic in CHECKS and not marks.get(topic): add(topic,0)
    return marks


def snapshots(store):
    """Read verified export summaries, keyed by pair, never count a re-export twice."""
    seen={}
    for p in sorted((store/'accepted').glob('*.json')):
        try:
            data=load(p)
            if data.pop('stamp')!=fingerprint(data) or data['edition']!=p.stem: continue
            for row in data['cases']:
                if not all(re.fullmatch('[0-9a-f]{64}',key) for key in (row['proof'],data['story'],p.stem)): continue
                if row['topic'] not in CHECKS or row['result'] not in ('mixed','worse','fixed'): continue
                if row['change'] not in ('line_change','other_inputs','slot_order','condition_change','reference_change','unchanged','shot_bindings','prompt_text','set_reanchor'): continue
                a,b=row['frames']
                if any(type(x)!=int or x<0 for x in (a,b)): continue
                result=row['result']
                mode=result if result!='fixed' else ('unused' if not b else 'splice' if a else 'replacement')
                key=row['proof']
                # Be conservative if a later export used a different part.
                rank=['replacement','splice','unused','mixed','worse'].index(mode)
                if key not in seen or rank>seen[key][0]:
                    seen[key]=(rank,row['topic'],data['story'],mode,row['change'])
        except (OSError,TypeError,IndexError,AttributeError,KeyError,ValueError,RecursionError): continue
    return seen


def lookup(film,ids,registry=None,*,family=None):
    store=STORE if registry is None else Path(registry)
    scope=set(ids)
    wanted=defaultdict(dict)
    for c in film['clips']:
        if c['id'] in scope:
            for k,v in cues(film,c).items(): wanted[k][c['id']]=sorted(v)
    if not wanted: return []
    seen=defaultdict(set)
    cautions=set()
    for p in store.glob('*.json'):
        try:
            v=load(p)
            k=v['topic']
            if k in wanted and k in CHECKS and v['proof']==p.stem:
                seen[k].add(v['story'])
                if v.get('result') in ('mixed','worse'): cautions.add(k)
        except (OSError,TypeError,KeyError,ValueError):continue
    evidence=defaultdict(Counter)
    support=defaultdict(set)
    changes=defaultdict(Counter)
    patterns=defaultdict(lambda:defaultdict(set))
    for _,k,story,mode,change in snapshots(store).values():
        if k not in wanted: continue
        seen[k].add(story)
        if mode in ('mixed','worse'): cautions.add(k)
        if story==family: continue
        evidence[k][mode]+=1
        if mode=='replacement':
            support[k].add(story)
            changes[k][change]+=1
            patterns[k][change].add(story)
    rows=[]
    for k in sorted(seen,key=lambda t:(t not in cautions, t not in evidence, t)):
        item=dict(topic=k,check=CHECKS[k],families=len(seen[k]),shots=wanted[k])
        if k=='set_return' and 'missing_set' in wanted:
            item['inspect_set_binding']=wanted['missing_set']
        if k=='set_return' and 'portrait_background' in wanted:
            item['inspect_portrait_background']=wanted['portrait_background']
        if evidence[k]:
            item['other_edits']=dict(evidence[k])
            item['other_families_with_replacement']=len(support[k])
            if changes[k]: item['changes']=dict(changes[k])
        if k in cautions:
            item['counterexample']=True
        if k in OPTIONS and family and support[k] and k not in cautions:
            item['review_question']=OPTIONS[k]
        # Show concentration by independent story rather than by number of retries.
        repeated={key:len(v) for key,v in patterns[k].items() if len(v)>1}
        if repeated:
            item['recurring_changes']=repeated
            item['review_priority']='isolate_side_effects' if k in cautions else 'design_control'

        rows.append(item)
    return rows


def recall(root,film,ids):
    try:
        config=root/'.direction/family.json'
        family=fingerprint(ident(load(config)['family'])) if config.is_file() else None
        rows=lookup(film,ids,family=family)
        # A status request can cover a full feature. Detailed evidence stays in focused calls.
        if len(ids)>4:
            return [dict(topic=r['topic'],clips=len(r['shots']),families=r['families'],
                         counterexample=r.get('counterexample',False)) for r in rows]
        # Keep common listening checks short. Never conceal a counterexample.
        for r in rows:
            if r['topic'] in ('repeat','direction_leak','diction') and not r.get('counterexample'):
                r.pop('review_question',None)
        return rows
    except (OSError,TypeError,ValueError,AttributeError,KeyError,IndexError,OverflowError,RecursionError):
        return []

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    p.add_argument('family')
    p.add_argument('topic',choices=list(CHECKS)+['sync'])
    p.add_argument('result',nargs='?')
    p.add_argument('keys',nargs='*')
    a=p.parse_args()
    print(sync(a.root,a.family) if a.topic=='sync' else mark(a.root,a.topic,a.keys,a.result,a.family))
