"""One shooting plan for board, review, local execution and SSH snapshots."""
import re
from worker import load
from sources import image_spec, verified_hash, verify_image, voice_seconds

TAG=re.compile(r'@([A-Za-z0-9_-]+)')
def ident(value):
    if not isinstance(value,str) or not re.fullmatch('[A-Za-z0-9_-]+',value):
        raise ValueError(f"Invalid ID {value!r}")
    return value

def clean(value):
    if not isinstance(value,str) or not value.strip() or any(c in value for c in '<>\n\r') or re.search(r'\[Shot\s',value,re.I):
        raise ValueError(f"Use plain text without H3 tags: {value!r}")
    return value.strip()

def get_plan(root):
    plan=load(root/'film.json')
    ids=[ident(c['id']) for c in plan['clips']]
    if len(ids)!=len(set(ids)): raise ValueError("Repeated clip ID")
    for key in plan['assets']: ident(key)
    return plan


def compile_clip(film,c):
    from coverage_map import Coverage, voice_choices, enabled, warnings_for, direction
    assets=film['assets']
    shots=c['shots']
    pe=enabled(film,c)
    names={}
    appearances={}
    coverage=Coverage(assets)
    speakers=list(dict.fromkeys(l[0] for q in shots for l in q.get('lines',[])))
    warnings=[]
    voice_map=voice_choices(film,c,speakers,warnings)
    audio={k:f'<Audio {n}>' for n,k in enumerate(voice_map,1)}
    rendered=[]
    elapsed=0
    transcript=[]
    for i,q in enumerate(shots,1):
        seconds=q['s']
        if type(seconds) not in [int,float] or not 0<seconds<=15: raise ValueError('Invalid shot duration')
        seen={}
        def sub(m):
            key=ident(m[1])
            if key not in assets: raise ValueError(f"Unknown reference @{key}")
            label=names.setdefault(key,f"<Subject {len(names)+1}>")
            appearances.setdefault(key,set()).add(i)
            seen[key]=label
            return label
        def visual(field):
            text=TAG.sub(sub,clean(q[field]))
            if '@' in text: raise ValueError('Malformed asset tag')
            return text
        def cue(field):
            return visual(field).rstrip('. ')+'.' if q.get(field) else ''
        landing=cue('land_on')
        text=visual('view')
        camera=cue('camera')
        if any(set(TAG.findall(q.get(k) or ''))-set(seen) for k in ('fx','cut_on')):
            raise ValueError('Use plain sound descriptions for offscreen effects. Introduce visible subjects in the view, not an effect or exit cue.')
        fx,exit_cue=cue('fx'),cue('cut_on')
        record=coverage.map(q,seen,i)
        unseen=set(q.get('offscreen',[]))
        if unseen & seen.keys() or unseen-{l[0] for l in q.get('lines',[])}:
            raise ValueError(f'Shot {i}: use offscreen only for a voice outside this view')
        ms=round(elapsed*1000)
        prefix=f"[Shot {i}] "+(f"At 00:{ms//1000:02d}.{ms%1000:03d}, hard cut to " if i>1 else "")
        parts=[prefix+(landing+' ' if landing else '')+text]
        if camera: parts.append(camera)
        placement=coverage.cues(record)
        if placement and record['frame']['use']!='exit': parts.append(placement)
        units=0
        for line in q.get('lines',[]):
            who,words,*rest=line
            words=clean(words)
            if re.fullmatch(r'[（(].*?[)）]',words): raise ValueError("Put a performance cue in view or sound")
            if (who not in seen and who not in unseen) or assets.get(who,{}).get('kind')!='cast' or assets[who].get('of'):
                raise ValueError(f"Speaker {who} missing from shot {i}. Mark @role in view, or declare offscreen")
            n=speakers.index(who)+1
            acting=direction(rest[0]) if rest else "conversationally"
            if len(rest)>1: raise ValueError("Expected [speaker, words, delivery?]")
            voice=direction(assets[who]["voice"])
            if who in audio: voice+=f", in the timbre of {audio[who]}"
            source=f"Offscreen voice (S{n})" if who in unseen else f"{names[who]} (S{n})"
            parts.append(f"{source}, {voice}, speaks {acting}: <d>[{clean(film.get('language','Chinese'))}] {words}</d>")
            transcript.append([i,who,words])
            units+=len(re.findall(r'[\u3400-\u9fff]|[a-zA-Z0-9]+',words))
        if units>seconds*5.6: warnings.append(f"Shot {i}: listen for rushed words ({units} units/{seconds}s)")
        visible_cast=any(assets[k]['kind']=='cast' for k in seen)
        if visible_cast and not any(l[0] in seen for l in q.get('lines',[])):
            parts.append("Visible mouths stay closed." if pe else "Silent reaction, lips closed.")
        if fx: parts.append(fx)
        if exit_cue:
            parts.append(('Cut as ' if i<len(shots) else 'Finish as ')+exit_cue)
        if placement and record['frame']['use']=='exit': parts.append(placement)
        elapsed+=seconds
        rendered.append(" ".join(parts))
    if not 1<=elapsed<=15.000001: raise ValueError(f"{c['id']}: Ref2VA requires a clip within 1–15s")
    coverage.validate()
    defs=[]
    retain=[]
    for k,label in names.items():
        row=assets[k]
        defs.append(coverage.describe(k,label))
        where=', '.join(f"[Shot {a}]" for a in sorted(appearances[k]))
        policy="fully_preserved - face, age and costume" if row['kind']=='cast' else "partially_preserved - design and colors, adapt perspective"
        if pe and row['kind']=='cast':
            policy="fully_preserved - one identity, age and costume. Use the shot's pose and background."
        if pe and row['kind']=='prop':
            policy="partially_preserved - object identity and scale. Follow the shown state per shot."
        retain.append(f"{label} (appears in {where}): {policy}.")
    coverage.anchor_text(defs,retain)
    for k,ref in audio.items():
        label=names.get(k,'the offscreen voice')
        if pe:
            label+=f' (S{speakers.index(k)+1})'
            defs.append(f'{ref} is the voice-timbre reference for {label}.')
        retain.append(f"{ref}: reference - only the vocal timbre of {label}, discard words and background.")
    if pe:
        # Free-form setup often paraphrases lines or gives H3 a sentence to read.
        # Keep only screen direction and exact speech on this path.
        summary=f"[reference generation] {len(shots)} shot"+('s' if len(shots)!=1 else '')+f" over {elapsed:g} seconds. "
        summary+=("Only marked lines are spoken, once each. Sync visible speakers only. Keep room tone and action sounds."
                  if speakers else "Location ambience and physical action sounds only.")
        warnings.extend(warnings_for(shots,elapsed))
    else:
        policy=("Only the marked dialogue is audible, each line once. Sync only the named speaker's lips. Others listen silently."
                if speakers else "Only physical sounds of the location and movement.")
        setup=clean(c['setup'])+' ' if c.get('setup') else ''
        summary=f"[reference generation] {setup}{policy}"
    prompt="\n\n".join(key+":\n"+value for key,value in [
        ('subject_definitions','\n'.join(defs)),('summary',summary),
        ('retention_analysis','\n'.join(retain)),('detailed_description',direction(film['style'])+'\n'+'\n'.join(rendered)),
        ('overall_soundscape',direction(c['sound'])),('non_diegetic_music','N/A')])
    result=dict(id=ident(c['id']),prompt=prompt,seconds=round(elapsed,3),seed=int(c['seed']),images=list(coverage.images),
                voices=voice_map,dialogue=transcript,warnings=warnings)
    if pe: result['coverage']=coverage.per_shot
    pins={}
    for shot,row in zip(shots,coverage.per_shot):
        present={k for group in row['refs'].values() for k in group}
        if 'frame' in row: present.add(row['frame']['image'])
        for key,sha in shot.get('pins',{}).items():
            if key not in present or pins.setdefault(key,sha)!=sha:
                raise ValueError(f'Review outdated image pin for {key}')
    if pins: result['pins']=pins
    return result


def bind(root,film,plan,*,display_cache=None):
    files=[]
    audio_seconds=0
    if len(plan["voices"])>3: raise ValueError("H3 accepts up to 3 voice samples. Split the exchange or leave a speaker unpinned.")
    for key in plan['images']:
        folder,spec=image_spec(root,film['assets'],key,verify=True,cache=display_cache)
        sha=verify_image(folder,spec,display_cache)
        if key in plan.get('pins',{}) and plan['pins'][key]!=sha:
            raise ValueError(f'Inspected image has changed for {key}. Check the new asset before repinning.')
        files.append(dict(type='image',uri=(folder/'generated.png').resolve().as_uri(),sha256=sha))
    for key,sample in plan['voices'].items():
        folder=root/'voices'/ident(sample)
        info=load(folder/'receipt.json')
        if info['speaker']!=key: raise ValueError(f"Voice does not belong to {key}")
        path=folder/'sample.wav'
        sha=verified_hash(path,display_cache)
        if sha!=info['sha256']: raise ValueError(f"Changed input {path}")
        audio_seconds+=voice_seconds(path,info,display_cache)
        if audio_seconds>15.000001:
            raise ValueError(f'Check sample {sample}. H3 accepts up to 15s of voices combined.')
        files.append(dict(type='audio',uri=path.resolve().as_uri(),sha256=sha))
    return dict(prompt=plan['prompt'],task='ref2va',seed=plan['seed'],conditions=files,target=dict(duration_seconds=plan['seconds']))
