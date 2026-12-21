"""Check the story director's physical staging against the screenplay before photographing it."""
from copy import deepcopy
import hashlib
import json
import re



def supported_quote(quote, source):
    if not isinstance(quote,str) or not quote.strip():
        return False
    if quote in source:
        return True
    # A reviewer can cite two different source sentences in the same field.
    # Every nonempty fragment still has to be present verbatim.
    fragments=[s.strip() for s in re.split(r'[。！？；;\n]+',quote) if s.strip()]
    if ';' in quote and any(len(f)<4 for f in fragments):
        return False
    return bool(fragments) and all(s in source for s in fragments)


def physical_patch(patch, names):
    """Protect an observed change and keep shot endpoints aligned with registered cast."""
    beats=deepcopy(patch.get('beats'))
    if not isinstance(beats,list) or not beats or any(not isinstance(b,dict) or
        any(not isinstance(b.get(k),str) or not b[k].strip() for k in ('action','result')) for b in beats):
        raise ValueError('No physical beats.')
    opening=patch['opening']
    action=' '.join(x[k] for x in beats for k in ('action','result'))
    closing=patch['closing']
    for name,alias in names.items():
        if not isinstance(alias,str) or not alias.strip():continue
        actor=r'\b'+re.escape(alias)+r'\b'
        if (re.search(r'\b(?:empty|unoccupied) (?:[a-z-]+ ){0,3}(?:shop|room|hall|classroom|kitchen|office)\b', opening,re.I)
                and re.search(actor+r' (?:is already seated|is seated|sits waiting|has been waiting)\b',action,re.I)
                and not re.search(actor+r' (?:enters|arrives|sits down)\b',action,re.I)):
            raise ValueError('Empty room contradicts an already seated actor. Restrict what the opening shows.')
        if name not in patch['visible_roles'] and re.search(
                r'\b(?:reveals?|illuminat(?:es|ing)|shows?)\s+'+actor+r"(?:['’]s)?\s+(?:seated figure|face|body|eyes|profile)\b",
                ' '.join((opening,action,closing)),re.I):
            raise ValueError('Actor revealed on camera missing from visible_roles.')
    # A beat result can contain the only evidence of the payoff. Never discard
    # it merely because the final resting position is worded differently.
    result=beats[-1]['result'].strip()
    if result.rstrip('. ') not in closing:
        if closing.rstrip('. ') in result:
            closing=result
        else:
            closing=result.rstrip('. ')+'. '+closing
    beats[-1]['result']=closing
    return beats,closing


def locate_patch(patch,rows):
    """Advisory indices sometimes include imagined inserts. Never clamp to the last card."""
    index=patch.get('clip')
    if type(index) is not int:return
    if 1<=index<=len(rows):return index
    quote=patch.get('source_evidence')
    if not isinstance(quote,str):return
    anchors={j for j,row in enumerate(rows,1) for line in row.get('dialogue',[])
             if len(line.get('text',''))>=5 and line['text'] in quote}
    if len(anchors)==1:return anchors.pop()


def revise(agent, scene, board_rows, assets, names, scene_id, validate, *, boundary=None):
    brief=[{k: r.get(k) for k in ('title','seconds','visible_roles','director_beats','entry_state',
        'exit_state','continuity_refs','dialogue','render_spec','opening_payoff')} for r in board_rows]
    payload={'source':agent.source,'current_scene':scene,'scene_id':scene_id,
             'clips_in_order':brief,'cast':names,'registered_images':[
                 [k,a.get('name'),a.get('role')] for k,a in assets.items() if a.get('kind')=='image']}
    prompt="""You are the story director's continuity editor, before the shooting director.
Check physical cause and effect, scarce runtime, actor and object ownership, and continuity against the
source and this screenplay, including who is visible at the decisive action. Check exact counts and
physical response, positions of props before/after transfers, screen direction, sources of sounds,
and the literal meaning of time constraints. A scripted person performing a key choice must have a
photographable action and their identity available. Offscreen replies expressly motivated by the source
may stay offscreen: identify who produced the sound, the object/surface, and where it came from.
Remove repeated frozen holds: use previously omitted supporting actions from the same screenplay.
Replace statements about what the audience understands with a concrete action or observable outcome.
Return {"notes":"why","patches":[{"clip":1,"source_evidence":"verbatim substring of the source or this scene",
"visible_roles":["canonical name"],"continuity_refs":["registered scene / plot prop"],"opening":"English",
"beats":[{"action":"physical English; name who acts and where","result":"concrete visible or audible consequence"}],
"closing":"physical endpoint"}]}. 1-based clip indices. Only repair genuine mismatches; [] if matched.
Return all fields for every patch, keep literal dialogue, time, medium, scene and creative intent.
Use English cast aliases in visual prose and original names in visible_roles. Preserve intentional silence.
For an opening signal exchange show the source of the first signal when the screenplay identifies the
performer; the answer may be heard from the other location when the script calls for it.
For unchanged space bind its existing registered location image where its geography is visible,
and bind the decisive prop when available. Honor protected absence or offscreen roles.
Never call a space empty if someone is already waiting there. Frame only the visible area before
a reveal. Include all actors visible even briefly in visible_roles; a person may be hidden off camera.
Use one exact citation or a list of verbatim clauses separated by semicolons. The closing must
include the last observable result. No new plot, timing, camera cuts, stylization, dialogue or objects."""
    if boundary:
        payload['boundary']=boundary
        prompt += ' Every local line and its exact speaker are frozen. Never restate, move or stage speech, even for a visible character. Source quotes apply once across the entire film. Only correct observable gestures or positions.'
        prompt += (" Audit the actual proposed opening against the preceding exit. A scene name cannot be "
                   "seen on screen. Use existing story cues to make time, place and the cause of the first "
                   "action legible. Protect the wearer of each bag or accessory across the cut.")
    fingerprint=hashlib.sha256(json.dumps([payload,prompt],ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:16]
    key='continuity_'+scene_id+'_'+fingerprint
    quoted=agent.source+'\n'+json.dumps(scene,ensure_ascii=False)
    def checked(reply):
        patches=reply.get('patches')
        if not isinstance(patches,list) or not isinstance(reply.get('notes'),str):
            raise ValueError('Return notes and a list of patches (may be empty).')
        rows=deepcopy(board_rows); touched=set(); accepted=[]; rejected=[]
        for patch in patches:
            if not isinstance(patch,dict):
                raise ValueError('Each suggestion must identify the clip it changes.')
            idx=locate_patch(patch,rows); quote=patch.get('source_evidence')
            if idx is None or idx in touched:
                rejected.append({'clip':patch.get('clip'),'reason':'unresolved or duplicate optional note','patch':patch})
                continue
            if patch.get('clip')!=idx:
                patch=dict(patch,clip=idx,original_index=patch.get('clip'))
            from .rhythm_board import clean_text
            patch=deepcopy(patch)
            for k in ('opening','closing'):patch[k]=clean_text(patch.get(k),names)
            if isinstance(patch.get('beats'),list):
                for beat in patch['beats']:
                    if isinstance(beat,dict):
                        for k in ('action','result'):beat[k]=clean_text(beat.get(k),names)
            touched.add(idx)
            if not supported_quote(quote,quoted):
                rejected.append({'clip':idx,'reason':'unsupported source citation','patch':patch})
                continue
            try:
                trial=deepcopy(rows); row=trial[idx-1]; role_names=patch.get('visible_roles')
                if not isinstance(role_names,list) or any(k not in names for k in role_names):
                    raise ValueError('Use registered canonical visible roles.')
                if any(k in role_names for k in row.get('offscreen_voice_only_roles',[])):
                    raise ValueError('Keep explicitly offscreen-only speakers out of frame.')
                for word in row.get('dialogue',[]):
                    if word.get('on_screen_or_offscreen','on_screen')=='on_screen' and word['speaker'] not in role_names:
                        raise ValueError('A correction must keep the visible speaker.')
                for k in ('opening','closing'):
                    if not isinstance(patch.get(k),str) or not patch[k].strip():raise ValueError('Physical endpoints required.')
                row['visible_roles']=role_names
                row['character_states']={k:v for k,v in row.get('character_states',{}).items() if k in role_names}
                row['director_beats'],end=physical_patch(patch,names)
                from .rhythm_board import check_physical
                check_physical([patch['opening'],patch['closing'],end]+
                               [b[k] for b in row['director_beats'] for k in ('action','result')],row.get('dialogue',[]))
                row['continuity_refs']=patch.get('continuity_refs')
                row['render_spec']={**row['render_spec'],'opening':patch['opening'],'closing':end}
                row.update(entry_state=patch['opening'],exit_state=end)
                rows=validate({'clips':trial})['clips']
            except (ValueError,TypeError,KeyError) as error:
                rejected.append({'clip':idx,'reason':str(error),'patch':patch})
            else:
                accepted.append(patch)
        return {'clips':rows,'notes':reply['notes'],'changes':accepted,'rejected_changes':rejected}
    answer=agent.artifact(key,lambda: agent.models.json(key,prompt,payload,
                    max_tokens=6000,validate=checked,provider=agent.config.get('studio_routes',{}).get('writer','doubao')))
    if answer.get('rejected_changes') and callable(getattr(getattr(agent,'s',None),'event',None)):
        agent.s.event('continuity_review_needed',stage=key,
                      issues=[{'clip':x['clip'],'reason':x['reason']} for x in answer['rejected_changes']])
    from .director_handoff import protect_signals
    return [protect_signals(old,new) for old,new in zip(board_rows,answer['clips'])]
