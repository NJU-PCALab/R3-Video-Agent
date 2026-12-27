"""One subject can use several pictures. An anchor is a composition, never a new actor."""
from direct import clean, ident
from sources import dependencies
import re

VIEWS = {
    'portrait':'face', 'full':'front silhouette and costume', 'profile':'side silhouette',
    'back':'rear silhouette and costume', 'master':'geography', 'reverse':'reverse angle',
    'cross':'cross angle', 'hero':'shape and scale', 'detail':'surface detail',
}
CUE_FIELDS=('land_on','camera','fx','cut_on')


class Coverage:
    def __init__(self,assets):
        self.assets=assets
        self.images={}
        self.by_subject={}
        self.anchors=[]
        self.per_shot=[]

    def picture(self,k):
        return self.images.setdefault(k, f'<Picture {len(self.images)+1}>')

    def map(self,shot,seen,i):
        chosen={}
        refs=shot.get('refs',{})
        if set(shot.get('want',{}))-set(seen):
            raise ValueError(f'Unknown on-screen subject in shot {i} view preference')
        if not isinstance(refs,dict) or set(refs)-set(seen):
            raise ValueError(f'Unmatched reference override in shot {i}. Use the canonical @ID in view.')
        for owner in seen:
            base=self.assets[owner]
            if base.get('of') or base['kind'] not in ('cast','set','prop'):
                raise ValueError(f'Use the canonical @ID with refs for {owner}, or frame for a composition')
            value=refs.get(owner,owner)
            ids=value if isinstance(value,list) else [value]
            if not ids:
                raise ValueError(f'Empty image choice for {owner}')
            for key in ids:
                a=self.assets[ident(key)]
                if (a.get('of',key)!=owner or base['kind']!=a['kind'] or
                        a.get('view')=='sheet' or a.get('review_only')):
                    raise ValueError(f'{key} cannot represent {owner} in H3')
                self.picture(key)
                self.by_subject.setdefault(owner,{}).setdefault(key,[]).append(i)
            chosen[owner]=ids
        record={'shot':i,'refs':chosen}
        if shot.get('frame'):
            frame=shot['frame']
            if isinstance(frame,str): frame=dict(image=frame)
            key=ident(frame['image'])
            use=frame.get('use','composition')
            asset=self.assets[key]
            if asset['kind']!='frame' or asset.get('review_only') or asset.get('view')=='sheet' or use not in ('entry','exit','composition'):
                raise ValueError(f'Choose a single frame with entry, exit or composition in shot {i}')
            self.picture(key)
            self.anchors.append((i,key,use))
            record['frame']=dict(image=key,use=use)
        self.per_shot.append(record)
        return record

    def validate(self):
        if not 1<=len(self.images)<=9:
            raise ValueError('Expected 1–9 distinct images for Ref2VA')
        dependencies(self.assets,self.images)

    def describe(self,key,label):
        views=self.by_subject[key]
        row=self.assets[key]
        look=clean(row['look'])
        if list(views)==[key]:
            return f'{label} is {look} in {self.images[key]}.'
        parts=[]
        for k,shots in views.items():
            a=self.assets[k]
            use=a.get('provides') or VIEWS.get(a.get('view'),'appearance')
            scope=' for '+', '.join(f'[Shot {i}]' for i in sorted(set(shots))) if len(views)>1 else ''
            parts.append(f'{self.images[k]} supplies {clean(use)}{scope}.')
        return f'{label} is {look}. '+' '.join(parts)

    def anchor_text(self,defs,retain):
        by_image={}
        for i,k,use in self.anchors:
            by_image.setdefault(k,[]).append(f'[Shot {i}] {use}')
        for k,uses in by_image.items():
            pic=self.images[k]
            where=', '.join(uses)
            defs.append(f"{pic} is the framing reference for {where}, {clean(self.assets[k]['look'])}.")
            retain.append(f'{pic} ({where}): partially_preserved - blocking and framing only.')

    def cues(self,record):
        frame=record.get('frame')
        if frame:
            use={'entry':'Open on','exit':'End on','composition':'Frame to match'}[frame['use']]
            return f"{use} the placement in {self.images[frame['image']]}."
        return ''


def voice_choices(film,c,speakers,warnings):
    pinned=c.get('voices',{})
    styles=c.get('voice_style',{})
    if (set(pinned)|set(styles))-set(speakers):
        raise ValueError('Unused voice reference')
    bank=film.get('voice_bank',{})
    chosen={}
    for k in speakers:
        if k in pinned:
            if k in styles:
                warnings.append(f'{k}: explicit voices override voice_style. Remove the pin to use the bank.')
            if pinned[k] is not None:
                chosen[k]=ident(pinned[k])
            continue
        options=bank.get(k,{})
        mood=styles.get(k,'default')
        value=options.get(mood)
        if not value and mood!='default':
            warnings.append(f'{k}: no {mood} voice in bank, check neutral voice or audition')
        if not value:
            value=options.get('default')
        if value:
            chosen[k]=ident(value)
    return chosen


def enabled(film,c):
    # Confirming a canonical picture should pin bytes, never change a legacy prompt.
    return bool(c.get('pe',film.get('pe')) or any(
        any(q.get(k) for k in (*CUE_FIELDS,'frame','offscreen')) or
        any(pics not in (key,[key]) for key,pics in q.get('refs',{}).items())
        for q in c['shots']))


def direction(value):
    """No hidden subject mentions in fields that don't participate in binding."""
    text=clean(value)
    if '@' in text:
        raise ValueError('Put @ references in the shot view or its camera/action cues')
    return text


def warnings_for(shots,elapsed):
    messages=[]
    if elapsed<4:
        messages.append('Under 4s. Check the render profile and the actual motion window.')
    for i,q in enumerate(shots,1):
        if q.get('cut_on') and i==len(shots):
            messages.append(f'Shot {i}: final cue is an outgoing action, verify the next clip.')
        if i>1 and q.get('land_on') and not shots[i-2].get('cut_on'):
            messages.append(f'Shot {i}: check motivation on the outgoing side of this cut.')
        if q.get('camera') and re.search(r'\b(static|locked.off)\b',q['camera'],re.I) and re.search(
                r'\b(pan[s]?|zoom[s]?|tracking|crane|dolly|push.in)\b',q['view'],re.I):
            messages.append(f'Shot {i}: check still vs moving camera directions.')
    return messages
