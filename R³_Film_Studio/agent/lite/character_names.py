"""One bounded screen-name authority connecting visual prose to registered actors."""
from copy import deepcopy
import re

NAME = re.compile(r'[A-Za-z][A-Za-z0-9]*(?:[ -][A-Za-z0-9]+){0,5}')
RESERVED = re.compile(r'(?:Subject|Picture|Audio|Video|Shot)\s*\d+|S\d+', re.I)
QUOTED = re.compile(r'(<d>.*?</d>|"[^"\n]*"|“[^”]*”|「[^」]*」)', re.S)


def name(value):
    if (not isinstance(value, str) or value != value.strip() or len(value) > 64
            or not NAME.fullmatch(value) or RESERVED.fullmatch(value)):
        raise ValueError('screen_names must use short plain ASCII actor names, without reference labels or dialogue')
    return value


def resolve(cast, supplied=None):
    """Prefer stored names; fill omitted entries with stable, non-transliterated labels."""
    if supplied is not None and (not isinstance(supplied, dict) or set(supplied)-set(cast)):
        raise ValueError('screen_names keys must be exact canonical cast roles: ' + ', '.join(cast))
    supplied = supplied or {}
    ordered = sorted(cast, key=lambda role: (cast[role].get('image_asset_id') or '', role))
    fallback = {role: f'Character {index}' for index, role in enumerate(ordered, 1)}
    result = {}
    for role, spec in cast.items():
        stored = spec.get('screen_name')
        if stored is not None and role in supplied and supplied[role] != stored:
            raise ValueError('screen_names conflicts with the stored name for ' + role)
        result[role] = name(stored if stored is not None else supplied.get(role, fallback[role]))
    owners = {}
    for role, alias in result.items():
        for value in (alias, role if isinstance(role, str) and role.isascii() and NAME.fullmatch(role) else alias):
            key = re.sub(r'^the ', '', value.casefold())
            if key in owners and owners[key] != role:
                raise ValueError('Ambiguous screen_names alias shared by ' + owners[key] + ' and ' + role)
            owners[key] = role
    return result


def for_clip(clip, cast, plan=None):
    supplied = clip.get('screen_names')
    active = supplied is not None or any(spec.get('screen_name') is not None for spec in cast.values())
    result = resolve(cast, supplied) if active else None
    if isinstance(plan, dict) and plan.get('screen_names') is not None:
        if result is None or resolve(cast, plan['screen_names']) != result:
            raise ValueError('Local screen_names must match the frozen source clip; register names in the film library')
    return result


def named_cast(cast, names):
    return {role: {**deepcopy(spec), 'screen_name': names[role]} for role, spec in cast.items()}


def unique_first(alias,names):
    """Only infer a proper-name abbreviation when there is no other possible owner."""
    words=alias.split()
    if len(words)!=2 or not all(re.fullmatch(r'[A-Z][a-z]+',w) for w in words):return None
    first=words[0]
    if first.lower() in {'the','old','new','young','little','tall','small','first','second','boy','girl',
             'father','mother','son','daughter','mr','mrs','miss','dr','captain','uncle','aunt','master','sir',
             'lady','king','queen','man','woman','child','student','officer','doctor','teacher','nurse','mom',
             'dad','grandma','grandpa','blue','red','black','white','yellow','green','left','right','may'}:return None
    if first in names or sum(first.lower() in other.lower().split() for other in names.values())!=1:return None
    return first


def label_direction(value, names, cast, subjects):
    """Replace exact actor names after visual sanitization, leaving quotes and speech alone."""
    if not names or not isinstance(value, str):
        return value
    labels = {}
    for role, alias in names.items():
        if role not in subjects:
            continue
        labels[alias] = subjects[role]
        first=unique_first(alias,names)
        if first:labels[first]=subjects[role]
        # Some directors split a registered CamelCase name in English prose.
        spaced = re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])',' ',alias)
        if spaced!=alias and spaced not in names.values() and spaced not in names:
            labels[spaced]=subjects[role]
        if isinstance(role, str) and role.isascii() and NAME.fullmatch(role):
            labels[role] = subjects[role]
    if not labels:
        return value
    pattern = re.compile(r'(?<![A-Za-z0-9_])(?:' + '|'.join(re.escape(k) for k in sorted(labels,key=len,reverse=True)) + r')(?![A-Za-z0-9_])')
    parts = QUOTED.split(value)
    for index in range(0,len(parts),2):
        parts[index] = pattern.sub(lambda match: labels[match[0]], parts[index])
    return ''.join(parts)


def declaration(subject, screen_name):
    return f'{subject} is the actor named {screen_name} in visual directions.'


def check_caption(caption, bindings):
    for row in bindings:
        if caption.count(declaration(row['subject_label'],row['screen_name'])) != 1:
            raise ValueError('H3 prompt lost its explicit actor-name to image-subject declaration')


def speech_check_direction(value, bindings):
    # A trusted label followed by 's is still a possessive, not an opening quote.
    # Remove labels only from the guard's view; speech verbs and quotes stay visible.
    for row in bindings:
        value = value.replace(row['subject_label'],'BoundActor')
    return value


def rows(names, subjects, images):
    return [{'role':role, 'screen_name':names[role], 'subject_label':subjects[role],
             'image_asset_id':image['id'], 'image_sha256':image['sha256']}
            for role,image in images.items()]


def expected_rows(clip, references, config, names):
    from . import character_stages
    cast = config['generation_contract']['cast']
    by_id = {ref['id']:ref for ref in references}
    fallbacks = {row['asset_id']:row for row in clip.get('reference_image_fallbacks',[])}
    subjects, images = {}, {}
    for role in sorted(cast):
        spec = cast[role]
        stage = clip.get('character_stage_bindings',{}).get(role) if character_stages.enabled(config) else None
        ident = stage['image_asset_id'] if stage else spec['image_asset_id']
        if fallbacks.get(ident,{}).get('mode') == 'omitted' and ident not in by_id:
            subjects[role] = f'<Subject {len(subjects)+1}>'
            continue
        image = character_stages.resolve_image(clip,role,by_id,config) if stage else by_id.get(ident)
        aliases = [a for a in spec.get('approved_image_aliases',[]) if a.get('asset_id') in by_id] if not stage else []
        if image is not None and aliases or len(aliases)>1:
            raise ValueError('Ambiguous actual image for visual actor name ' + role)
        if image is None and aliases:
            alias, = aliases
            image = by_id[alias['asset_id']]
            if alias.get('parent_image_asset_id') != ident or image.get('sha256') != alias.get('sha256'):
                raise ValueError('Visual actor alias differs from its approved image')
        if image is not None:
            if image.get('kind') != 'image':
                raise ValueError('Visual actor name requires its bound image')
            subjects[role] = f'<Subject {len(subjects)+1}>'
            images[role] = image
    return rows(names,subjects,images)
