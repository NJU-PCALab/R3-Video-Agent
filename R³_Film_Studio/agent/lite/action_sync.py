"""Spatial rewrites require one last comparison to the *source*, before coverage."""
from copy import deepcopy
from . import binding_contract as bc,director_handoff
from .storage import read

GUIDE="""You supervise physical continuity for a professional shoot. Compare ORIGINAL source
requirements to current actions. Retain compatible actions and never move lines, change cast, invent
props or revise untouched clips. Resolve concrete mismatches in approach, travel direction, who
turns first, contact, reactions, geography, and mouth occlusion. Explicitly check ALL clips, including
near misses. For a fork or a route choice, evaluate the FIRST TWO CLIPS TOGETHER. The actor who follows
must NOT turn first, even a foot, head or shoulder. Stage the initial heading in BOTH actors.
Remove an early turn, then put the follower's change of direction WITH the leader in the next clip,
keeping both options visible. A turn is a required movement. Retain natural foot and hand reach,
no improvised hand-to-foot contact, no miming or props as placeholders for dialogue.
If an actor's hand or object would cover their own dialogue, replace it with a clean
alternative such as a raised palm stopping below the chin. Keep both faces clear while speaking.
Use only visible physical action and result in English with supplied names. Do not write "speaks", "states", "explains", "says", "rule", "asks" or "answers" in any physical field. No speech or dialogue
descriptions, mental state, timestamps, lens terms or camera directions in action/result. Optics go in
camera. Each changed clip needs one VERBATIM unabridged contiguous quote from the original
Chinese source as evidence, and a FULL replacement of all beats, including compatible ones.
If source states 'say the rule FIRST, ONLY THEN perform the action', dedicate a preparation beat,
then attach "after_quote":"exact Chinese dialogue from this clip" to the ACTION beat itself.
Use the supplied dialogue.text exactly. Do not annotate ordinary gestures or simultaneous reactions.
No numbers for timing. Each clip may have at most one explicitly delayed action. Use only local lines.
Respond with JSON {"patches":[{"id":"clip_001","evidence":"source substring","opening":"English",
"camera":"English","beats":[{"action":"English","result":"English"},
{"action":"English","result":"English","after_quote":"exact local line ONLY when necessary"}]}]}.
Omit after_quote when not necessary. Return an empty patches array only if all actions agree."""


def ordered_beats(raw,dialogue):
    if not isinstance(raw,list) or not 1<=len(raw)<=4:raise ValueError('One to four beats required')
    line=beat=0
    beats=deepcopy(raw)
    for i,b in enumerate(beats,1):
        if not isinstance(b,dict) or not {'action','result'}<=b.keys() or b.keys()-{'action','result','after_quote'}:
            raise ValueError('Expected action/result, optionally after_quote')
        quote=b.pop('after_quote',None)
        if not quote:continue
        hits=[j for j,l in enumerate(dialogue,1) if l['text']==quote]
        if line or len(hits)!=1:raise ValueError('after_quote must match one exact local line unambiguously.')
        line,beat=hits[0],i
    return beats,line,beat


def apply(plan,source,doc):
    from .rhythm_board import check_physical
    from .coverage_fix import fact
    if not isinstance(doc,dict) or not isinstance(doc.get('patches'),list):raise ValueError('Return a patches array')
    result=deepcopy(plan)
    rows={c['id']:c for c in result['clips']}
    seen=set()
    assets={a['id']:a for a in result['assets']}
    for patch in doc['patches']:
        if not isinstance(patch,dict) or not isinstance(patch.get('id'),str):raise ValueError('Expected a clip id')
        ident=patch.get('id')
        c=rows.get(ident)
        if not c or ident in seen or any(c.get(k) for k in ('camera_contract','dialogue_timeline','approved_setup_count','camera_segments','locked')):
            raise ValueError('Only one correction per editable source clip.')
        seen.add(ident)
        ref=patch.get('evidence')
        if not isinstance(ref,str) or len(ref.strip())<4 or ref not in source:raise ValueError('A single exact source excerpt is required for '+ident)
        beats,line,beat=ordered_beats(patch.get('beats'),c['dialogue'])
        fields=[patch.get('opening'),patch.get('camera')]+[b[k] for b in beats for k in ('action','result')]
        if not all(fact(val) for val in fields):raise ValueError('Use short concrete English staging and optics only.')
        check_physical([fields[0],*fields[2:]],c.get('dialogue',[]))
        c.pop('action_boundary',None)
        c['director_beats']=beats
        c['entry_state']=fields[0];c['exit_state']=fields[-1]
        c['render_spec']=dict(c['render_spec'],opening=fields[0],camera=fields[1])
        director_handoff.prepare(c,assets)
        c['action']=c['render_spec']['action']
        c['action_beats']=[dict(action=c['action'],visible_result=fields[-1])]
        if line:c['action_boundary']=dict(line=line,beat=beat,anchor=bc.digest([c['dialogue'],beats]))
    return result


def reconcile(agent,plan):
    if not (agent.config.get('director_handoff') and agent.config.get('studio_sound_design')
            and read(agent.s.run/'artifacts/screenplay_spatial_audit.json')):return plan
    columns=('id','scene_id','visible_roles','seconds','director_beats','entry_state','exit_state','dialogue')
    payload=dict(source=agent.source,names=plan['clips'][0].get('screen_names'),
                 clips=[{k:c.get(k) for k in columns} for c in plan['clips']])
    revised=_review(agent,plan,payload,GUIDE,'order',())
    for indexes in crossing_groups(revised['clips']):
        ids=[revised['clips'][i]['id'] for i in indexes]
        selected=[{k:revised['clips'][i].get(k) for k in columns} for i in indexes]
        revised=_review(agent,revised,dict(source=agent.source,names=payload['names'],clips=selected),
                        CROSS,'crossing',ids)
    return revised


def crossing_groups(cards):
    """Parallel solo angles ending on a two-shot. Never borrow a face from the next card."""
    for i in range(2,len(cards)):
        a,b,c=cards[i-2:i+1]
        if a.get('dialogue') or b.get('dialogue'):continue
        x,y,z=[set(k.get('visible_roles') or []) for k in (a,b,c)]
        if len(x)!=1 or len(y)!=1 or x==y or x|y!=z:continue
        if any(k.get('camera_contract') or k.get('locked') for k in (a,b,c)):continue
        if any(name and name in str(k.get('director_beats')) for k in (a,b)
               for role,name in (k.get('screen_names') or {}).items() if role not in k['visible_roles']):
            yield (i-2,i-1,i)


CROSS="""Repair exactly these three consecutive cards. The first two are parallel SOLO views.
A person absent from visible_roles has leaked into action/result or framing. Keep the
registered cast for each card. Never name, refer to, glimpse or describe anyone else
in either solo view. Keep first and second paths distinct as required by source.
Both look back independently and see a clear path before redirecting. Stage a shared landmark
only as visible to each solo actor. No unmotivated waiting or counting steps.
Reserve the first joint view and their actual approach from opposite sides for the third card.
Show a near miss from motion through a visible abrupt stop, no collision, THEN reaction.
Never begin with a completed stop. Protect every existing gesture compatible with the above.
Hands below chin throughout. Use no speech or mouth words, internal intent, repeated action,
or directions to speak. Keep camera terms out of action/result. Do not introduce an extra event.
Only output JSON {"patches":[{"id":"clip_...","opening":"English physical initial pose",
"camera":"English physical composition","evidence":"one contiguous exact quotation from the Chinese source",
"beats":[{"action":"English visible action","result":"English physical outcome"}]}]}.
Return all three corrections in order, 2 or 3 concise physical beats each."""


def _review(agent,plan,payload,instruction,kind,ids):
    key='continuity_'+kind+'_'+bc.digest([payload,instruction])[:20]
    def check(raw):
        result=apply(plan,agent.source,raw)
        if ids:
            if [p.get('id') for p in raw['patches']]!=ids:raise ValueError('Protect the three adjacent cards and their order')
            for card in result['clips']:
                if card['id'] not in ids:continue
                for who,name in (card.get('screen_names') or {}).items():
                    if name and who not in card['visible_roles'] and name in str(card['render_spec']):
                        raise ValueError('Remove even background references to an absent performer in '+card['id'])
        bc.validate_source(result,agent.config)
        return raw
    doc=agent.artifact(key,lambda:agent.models.json(key,instruction,payload,max_tokens=7400,validate=check,
        provider=agent.config.get('studio_routes',{}).get('writer','doubao')))
    check(doc)
    return apply(plan,agent.source,doc)


def clock(clip,table,labels,cast,subjects):
    from .character_names import label_direction
    b=clip.get('action_boundary')
    if not b:return ''
    beats=clip['director_beats']
    if b['anchor']!=bc.digest([clip['dialogue'],beats]):raise ValueError('Order constraint needs refreshed blocking')
    end=table[b['line']-1]['end_s']
    cue=label_direction(beats[b['beat']-1]['action'],labels,cast,subjects).rstrip('.')
    return f' Keep the prior state through the scheduled line ending at {end:g}s. Only afterward, in its designated setup, perform this action once: {cue}.'
