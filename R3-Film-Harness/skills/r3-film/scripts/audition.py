"""Compare two edits with their actual neighbors. Never start a worker or change the cut."""
import json
from pathlib import Path
import tempfile

from audit import read_evidence, source_length
from cut import compose, proposal, selected, record
from direct import ident,compile_clip
from events import edit_id
from handoff import edge
from review import resolve
from speech_edit import review_audio
from timeline import picture,ranges
from worker import digest,fingerprint,load,write


def context(film,picks,cid):
    clips=[c['id'] for c in film['clips']]
    if cid not in clips or cid not in picks:
        raise ValueError('Audition against a current selected clip')
    i=clips.index(cid)
    scope=clips[max(0,i-1):i+2]
    return dict(plan=fingerprint(compile_clip(film,film['clips'][i])),
                neighbors=[[k,edit_id(picks[k]) if k in picks else None] for k in scope])


def source(root,pick):
    folder,receipt=resolve(root,pick['clip']+'/'+pick['take'],pick)
    if receipt['sha256']!=pick['sha256']: raise ValueError('Selected source changed')
    return folder,receipt


def build(root,edit,pre,post,size,probe,out,side):
    folder,info=source(root,edit)
    tracks=pre+[(folder,edit,info['facts'])]+post
    temp=out/side
    temp.mkdir()
    media,timeline,facts=compose(temp,tracks,probe,size)
    dest=out/'publish'/(side+'.mp4')
    media.rename(dest)
    current=timeline[len(pre)]
    kept=ranges(edit)
    audio=review_audio(read_evidence(folder,info),kept,source_length(folder,info['facts']))
    return dict(take=edit['take'],sha256=digest(dest),frames=facts['frames'],
                start=current['from_frame'],end=current['to_frame_exclusive'],spans=kept,
                crop=edit.get('crop'),gain=edit.get('gain_db',0),audio=audio['flags'])


def preview(root,film,edit,seconds,probe):
    if not 1/24<=seconds<=15: raise ValueError('Context must be 1 frame to 15 seconds')
    picks=selected(root)
    cid=edit['clip']
    ctx=context(film,picks,cid)
    previous=picks[cid]
    if picture(previous)==picture(edit): raise ValueError('Trial is identical to the selected edit')
    folder,info=source(root,previous)
    size=(info['facts']['width'],info['facts']['height'])
    pre,post=[],[]
    started=False
    for key,signature in ctx['neighbors']:
        if key==cid:
            started=True
        elif signature:
            clip,meta=source(root,picks[key])
            handles=edge(picks[key],round(seconds*24),tail=not started)
            (post if started else pre).extend((clip,h,meta['facts']) for h in handles)
    parent=root/'trials'
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as work:
        tmp=Path(work)
        publish=tmp/'publish'
        publish.mkdir()
        before=build(root,previous,pre,post,size,probe,tmp,'before')
        after=build(root,edit,pre,post,size,probe,tmp,'after')
        data=dict(id=cid,title=film['title'],before=before,after=after,context=ctx,edit=edit)
        template=Path(__file__).with_name('audition.html').read_text(encoding='utf-8')
        text=json.dumps(data,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
        (publish/'index.html').write_text(template.replace('/*TRIAL*/',text),encoding='utf-8')
        data['page']=digest(publish/'index.html')
        identity=fingerprint(data)[:16]
        write(publish/'trial.json',data)
        final=parent/identity
        if final.exists(): read_trial(root,identity)
        else: publish.rename(final)
    return dict(trial=identity,preview=f'trials/{identity}/index.html',target=cid+'/'+edit['take'],
                delta_frames=after['frames']-before['frames'],audio_cues=after['audio'])


def read_trial(root,identity):
    folder=root/'trials'/ident(identity)
    data=load(folder/'trial.json')
    if (fingerprint(data)[:16]!=identity or digest(folder/'index.html')!=data['page']
        or any(digest(folder/(k+'.mp4'))!=data[k]['sha256'] for k in ('before','after'))):
        raise ValueError('Trial changed. Create and review a fresh comparison')
    return data


def adopt(root,film,key,identity,note):
    data=read_trial(root,identity)
    e=data['edit']
    fresh=proposal(root,key,e['start'],e['end'],e['crop'],e['omit'],e['gain_db'])
    if fresh!=e: raise ValueError('Use the exact take in the trial')
    def guard(picks):
        if context(film,picks,e['clip'])!=data['context']:
            raise ValueError('Neighbor, board or selection changed. Review a new comparison')
    selected_before=selected(root)
    guard(selected_before)
    for name,sig in data['context']['neighbors']:
        if sig: source(root,selected_before[name])
    return record(root,'select',note=note,guard=guard,trial=identity,**fresh)
