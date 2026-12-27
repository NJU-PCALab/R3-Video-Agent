"""Portable, offline production notes. Deliberately omit machine and profile paths."""
import html,json,os
from pathlib import Path
from worker import load,write
from cut import history,selected
from prepare import target,delta,same_binding
from review import possible_spoken_direction,resolve

def page(root,film,plans):
    def relative(p):
        return p.relative_to(root).as_posix() if p.is_file() else ''
    cache={}
    entries=[]
    picks=selected(root)
    for c,p in zip(film['clips'],plans):
        key=c['id']
        takes=[]
        intended=target(root,film,p,cache)
        for f in sorted((root/'takes'/key).glob('*/receipt.json'), key=lambda f:f.stat().st_mtime_ns):
            d=f.parent
            try:
                ref=picks.get(key,{})
                _,info=resolve(root,key+'/'+d.name,ref if ref.get('take')==d.name else None)
                b=load(d/'binding.json')
                actual=load(d/'request.json')['prompt']
            except (KeyError,OSError,TypeError,ValueError,AttributeError): continue
            evidence=d/'evidence.json'
            try: observed=load(evidence) if evidence.exists() else None
            except (ValueError,OSError): observed=None
            if not isinstance(observed,dict) or observed.get('video_sha256')!=info['sha256']: observed=None
            takes.append(dict(readback=possible_spoken_direction(actual,observed),name=d.name,media=relative(d/'native.mp4'),frames=relative(d/'frames.jpg'),
                facts=info['facts'],prompt=actual,match=same_binding(b,p) and not delta(d,intended),
                chosen=picks.get(key,{}).get('take')==d.name and picks[key]['sha256']==info['sha256'],
                observed=observed))
        entries.append(dict(**p,beat=c.get('beat') or c.get('intent') or key,intent=c.get('intent',''),shots=c['shots'],takes=takes))
    from inventory import inventory,voice_rows
    assets=inventory(root,film,cache)
    for k,a in film['assets'].items():
        assets[k].update(name=a.get('name',k),look=a.get('look') or film['assets'].get(a.get('of'),{}).get('look',''))
    voices=voice_rows(root,film,cache)
    cuts=[]
    from timeline import cut_index
    for row,file,edit in cut_index(root,film,picks):
        if not file: continue
        meta=file.with_name('edit.json')
        try:
            captions=load(meta.with_name('subtitles.json'))
            if not isinstance(captions,list): captions=[]
        except (OSError,ValueError): captions=[]
        chapters=[dict(id=e['clip'],start=e['from_frame']/24) for e in edit['timeline']]
        cuts.append(dict(name=meta.parent.name,src=relative(file),seconds=edit['facts']['frames']/24,
                         partial=bool(edit['missing']),chapters=chapters,poster=relative(meta.with_name('poster.jpg')),
                         captions=captions,state=row['state'],desk=relative(meta.with_name('audit.html'))))
    cuts.sort(key=lambda c: c['state']!='current')
    from delivery import editions
    finished=[]
    for item in editions(root):
        loc=root/'post'/item['name']/'result'
        finished.append(dict(name=item['name'],src=relative(loc/'film.mp4'),seconds=item['seconds'],
                             chapters=item['chapters'],partial=False,poster='',captions=[],
                             state='accepted',desk=relative(loc/'review.html')))
    cuts=finished+cuts
    from dramaturgy import preview
    data=dict(name=film['title'],assets=assets,rows=entries,notes=history(root),cuts=cuts,voices=voices,story=preview(film))
    body=Path(__file__).with_name('screen.html').read_text(encoding='utf-8')
    body=body.replace('<!--DATA-->',json.dumps(data,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026'))
    tmp=root/f'.board.{os.getpid()}.tmp'
    tmp.write_text(body,encoding='utf-8')
    tmp.replace(root/'board.html')

def report(root,film):
    from direct import compile_clip
    plans=[compile_clip(film,c) for c in film['clips']]
    page(root,film,plans)
    write(root/'board.json',plans)
    print('board.html |',len(plans),'clips,',sum(len(c['shots']) for c in film['clips']),'planned shots,',
          sum(len(p['dialogue']) for p in plans),'lines,',sum(p['seconds'] for p in plans),'seconds')
    for p in plans:
        print(p['id'],p['seconds'],p['images'],p['voices'],*p['warnings'])
