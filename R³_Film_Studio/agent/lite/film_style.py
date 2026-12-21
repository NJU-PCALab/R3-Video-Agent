"""Optional whole-film rendering intent, independent of the chosen reference images."""
import hashlib
import re

VERSION = 'explicit_film_visual_style'


def normalize(value, source_sha256=None):
    if value is None:
        return None
    if not isinstance(value, dict) or value.get('version') != VERSION:
        raise ValueError('Film visual style needs its explicit contract version')
    text, digest = value.get('text'), value.get('source_sha256')
    if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 600
            or re.search(r'[\u3400-\u9fff\n\r<>]|\[\s*shot\b', text, re.I)
            or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
            or source_sha256 and digest != source_sha256):
        raise ValueError('Film visual style text or approved source binding differs')
    result = {'version': VERSION, 'text': text.strip(), 'source_sha256': digest,
              'medium': value.get('medium', 'explicit')}
    if result['medium'] not in ('2d', '3d', 'clay', 'stop_motion', 'graphic', 'explicit'):
        raise ValueError('Unknown explicit visual medium')
    if value.get('origin') in ('opening_descriptor', 'explicit'):
        result['origin'] = value['origin']
    return result


def opening_descriptor(source):
    """Only the initial film descriptor, never scene prose or dialogue, can infer a style."""
    if not isinstance(source, str):
        return ''
    lines = source.lstrip('\ufeff').splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith('#')):
        lines.pop(0)
    paragraph = []
    for line in lines:
        if not line.strip():
            break
        paragraph.append(line.strip())
    return ' '.join(paragraph)[:1000]


def from_source(source):
    opening = opening_descriptor(source)
    lead = re.split(r'[。！？!?\n]|(?<=\w)\.\s', opening, maxsplit=1)[0].strip()
    # A medium can occupy an entire comma-delimited field of an adaptation brief.
    # Do not infer it from scene actions, dialogue, props, or mixed media.
    if (re.match(r'^(?:取材|改编|根据|源自|故事改编)',lead)
            and not re.search(r'[“”‘’"<>]|不要|不用|拒绝|不是|混合|真人|实拍|非动画',lead)):
        fields=[v.strip() for v in re.split('[，,；;]',lead)]
        formats=[v for v in fields if re.fullmatch(
            r'(?:国风|唐风|古风|手绘|水墨|唯美|明快|日系|中国风|剪纸|与|和|风格化|电影感|[23]D|三维|二维){1,7}(?:动画|动漫|国漫)(?:风格|风)?',v,re.I)]
        if len(formats)==1:lead='全片'+lead
    # Source briefs may introduce the adaptation before the format, or
    # put the art direction in a separate, declarative format sentence.
    if not re.search(r'[“”‘’"<>]|不要|不用|拒绝|不是|混合|真人|实拍',opening):
        descriptions=[x.strip() for x in re.split(r'[。！？!?\n]',opening)]
        standalone=[x for x in descriptions if re.fullmatch(
            r'(?:国风|唐风|古风|手绘|水墨|唯美|明快|日系|中国风|动漫|剪纸|与|和|风格化|电影感|[23]D|三维|二维){1,7}(?:动画|动漫|国漫)(?:风格|风)?',x,re.I)]
        # A standalone medium descriptor may not have an animation suffix.
        standalone.extend(x for x in descriptions if re.fullmatch(
            r'(?:国风|古风|中国风|日系|水墨|唯美|明快)*手绘(?:国风|古风|中国风|日系|水墨)(?:风格|风)?',x))
        # Match an unambiguous opening field even when it already ends in 动画.
        # Quoted mentions, mixed formats and scene descriptions have no authority.
        if (len(standalone)==1 and standalone[0]==lead
                and not re.search(r'(?:不要|不用|不是|拒绝|混合|真人|实拍|非动画|3D|三维|定格|黏土|粘土)',opening,re.I)
                and re.fullmatch(r'(?:手绘|国风|古风|唯美|唐风|中国风|明快|二维|2D)*水墨(?:与剪纸)?(?:动画|动漫|国漫)(?:风格|风)?',lead,re.I)):
            lead='全片二维'+lead
        if len(standalone)==1 and not re.search(r'(?:[23]D|三维|二维|动画|动漫|国漫)',lead,re.I):
            lead='全片'+standalone[0]
        elif (re.match(r'^(?:取材|改编|根据|源自|故事改编)',lead) and
              re.search(r'[，,](?:明快|暖色|国风|水墨|手绘|日系|中国风|剪纸|与|和|风格化|电影感|[23]D|三维|二维){1,7}(?:动画|动漫|国漫)(?:风格|风)?$',lead,re.I)):
            lead='全片'+lead
    # Require an opening media descriptor. Do not infer style from a character's wish,
    # a quoted line, a prop painting, or a later scene's visual metaphor.
    if (not lead or re.search(r'[“”‘’"<>]', lead)
            or not re.match(r'(?:\d+\s*秒|时长|画幅|原创|全片|本片|整体|视觉|风格|制作|一部|手绘|手工|黏土|粘土|朱砂|国风|暖色|二维|三维|2D|3D|A\s+|An\s+)', lead, re.I)
            or re.search(r'(?:不要|不用|拒绝|不是|非)\s*(?:二维|三维|2D|3D|手绘|手工黏土)|\b(?:not|no|without)\s+(?:2d|3d|hand.drawn)', lead, re.I)):
        return None
    # English dimension tokens can describe props (e.g. a 3D printer). Only an
    # explicit rendering-medium phrase is authoritative in English descriptors.
    english_two = re.search(r'(?<![A-Za-z0-9])2D\s+(?:(?:hand[- ]drawn|ink[- ]wash)\s+)?animat(?:ed|ion)\b', lead, re.I)
    english_three = re.search(r'(?<![A-Za-z0-9])3D\s+animat(?:ed|ion)\b', lead, re.I)
    chinese_three = re.search(r'三维动画|3D\s*(?:风格化动画|悬疑喜剧|动画|动漫)|国风定格质感的\s*3D', lead, re.I)
    two = bool(re.search(r'二维|手绘墨线动画|水墨与剪纸动画|手绘国风', lead) or english_two)
    three = bool(chinese_three or english_three)
    if (two and three) or ((two or three) and re.search(r'真人|实拍|live.action|photoreal', lead, re.I)):
        return None  # Mixed media needs an explicit field, not a guessed lock.
    if three:
        if re.search(r'黏土|粘土|彩纸|手绘|水墨', lead):
            return None
        text, medium = '3D animation', '3d'
        if '国风' in lead:
            text = 'Chinese-inspired ' + text
        if re.search(r'风格化|stylized', lead, re.I):
            text = text.replace('3D animation', 'stylized 3D animation')
        if '复古未来主义' in lead:
            text = text.replace('3D animation', 'retrofuturistic 3D animation')
        if '暖色' in lead:
            text = 'Warm-toned ' + text[0].lower() + text[1:]
        if '定格质感' in lead:
            text += ' with a stop-motion texture'
    elif two:
        medium = '2d'
        if '剪纸' in lead and '水墨' in lead:
            text='2D Chinese ink-wash and paper-cut animation'
        else:
            text = ('2D ink-wash animation' if re.search(r'水墨|ink.wash', lead, re.I) else
                '2D hand-drawn animation' if re.search(r'手绘|hand.drawn', lead, re.I) else '2D animation')
        if '墨蓝线稿' in opening and '平涂色块' in opening:
            text += ', ink-blue line art and flat color blocks'
    elif re.search(r'(?:黏土|粘土)与彩纸定格质感', lead):
        text, medium = 'Clay-and-cut-paper stop-motion animation', 'stop_motion'
    elif re.search(r'手工(?:黏土|粘土)动画', lead):
        text, medium = 'Handmade clay animation', 'clay'
    elif '朱砂' in lead and '煤黑' in lead and '木版画风' in lead:
        text, medium = 'Cinnabar-red and coal-black woodcut print visual style', 'graphic'
    else:
        return None
    return normalize({'version': VERSION, 'text': text, 'medium': medium,
                      'source_sha256': hashlib.sha256(source.encode()).hexdigest(), 'origin': 'opening_descriptor'})


def resolve(config, source=None):
    expected = config.get('source_text_sha256')
    if config.get('film_visual_style') is not None:
        result = normalize(config['film_visual_style'], expected)
        if source is not None and hashlib.sha256(source.encode()).hexdigest() != result['source_sha256']:
            raise ValueError('Explicit film style belongs to another source')
        return result
    result = from_source(source) if source is not None else None
    return normalize(result, expected) if result else None


def for_agent(agent):
    config = getattr(agent, 'config', {})
    style = getattr(agent, 'film_visual_style', None)
    return normalize(style, config.get('source_text_sha256')) if style is not None else resolve(config)


def image_prompt(prompt, style):
    """Keep image recipes subordinate to the source-bound visual medium."""
    if style is None:
        return prompt
    style = normalize(style)
    if style['medium'] in ('2d', '3d', 'clay', 'stop_motion', 'graphic'):
        # Remove the legacy templates' specific photography directives. Do not
        # rewrite the described objects, actors, physical states or camera views.
        defaults = (
            ('single live-action photographic ', 'single '),
            ('full-bleed photographic frame', 'full-bleed frame'),
            ('single photographic reference', 'single reference'),
            ('photographic reference sheet', 'reference sheet'),
            ('realistic photographic portrait', 'portrait'),
            (' Natural skin and material texture, restrained contrast, no illustrative treatment.', ''),
        )
        for old, new in defaults:
            prompt = prompt.replace(old, new)
    return (f"Film-wide reference-image style: {style['text'].rstrip('.')}. "
            'Use this rendering medium and visual treatment throughout the image. '
            'Use any parent images for identity, costume, geometry and layout. '
            'Interpret other directions as subject, physical state or composition within this visual style.\n' + prompt)


def image_request_prompt(agent, name, prompt):
    """Style a new request while preserving the exact original legacy request on replay."""
    style = for_agent(agent)
    if style is None:
        return prompt
    from .storage import read

    saved = read(agent.s.run / 'media' / 'images' / name / 'request.json', attempts=1)
    if saved is not None and saved.get('prompt') == prompt:
        return prompt
    return image_prompt(prompt, style)


def medium_conflicts(style, observed):
    if not style or not isinstance(observed, str):
        return False
    conflicts = {
        '2d': {'3d', 'clay', 'stop_motion', 'live_action', 'mixed'},
        '3d': {'2d', 'live_action', 'mixed'},
        'clay': {'2d', 'live_action', 'mixed'},
        'stop_motion': {'2d', 'live_action', 'mixed'},
        'graphic': {'3d', 'live_action', 'mixed'},
    }
    return observed in conflicts.get(style.get('medium'), ())


IMAGE_REVIEW_GUIDE = (
    '\nInspect the rendered asset itself and report observed_medium as one of '
    '2d, 3d, clay, stop_motion, graphic, live_action, mixed or unknown. '
    'Identify the medium of the entire render; realistic objects depicted in an illustration '
    'do not make it live action. Use unknown if uncertain.')


def clause(style):
    style = normalize(style)
    if style is None:
        return ''
    value = ('Film-wide visual style: ' + style['text'].rstrip('.') + '. '
             'Apply this same rendering medium to every frame and every camera setup. '
             'References guide identity, forms and layout, not an incompatible rendering medium.')
    if style['medium'] == '3d':
        value += ' Maintain modeled depth, dimensional shading and the same stylized materials in every view, including close details.'
    if style['medium'] == '2d':
        value += ' Keep 2D rendering throughout; do not switch to live action or 3D rendering.'
    return value


def inject(caption, style):
    instruction = clause(style)
    if not instruction:
        return caption
    outside = re.sub(r'<d>.*?</d>', lambda match: ' ' * len(match[0]), caption, flags=re.S)
    marker = re.search(r'\[Shot 1\]\s', outside)
    if marker is None:
        raise ValueError('Bound film style needs the existing first-shot direction marker')
    return caption[:marker.end()] + instruction + ' ' + caption[marker.end():]


def check_caption(caption, style):
    instruction = clause(style)
    if not instruction:
        return
    outside = re.sub(r'<d>.*?</d>', '', caption, flags=re.S)
    if outside.count(instruction) != 1 or caption.count(instruction) != 1:
        raise ValueError('H3 prompt lost or duplicated its silent whole-film visual style')


def portrait_prompt(spec,prompt,style,*,retry=False):
    """Canonical image prompt owns pose and inventory. Stage prose can include scene business."""
    base=spec.get('prompt') or ''
    bare=bool(re.search(r'\b(?:empty hands?|hands? (?:completely )?empty|no props|holding nothing)\b',base,re.I))
    result=prompt
    if bare:
        # Keep inventory and composition fixed, without discarding identity repairs.
        result=base
        if retry and isinstance(prompt,str) and prompt.strip() and prompt!=base:
            traits=[]
            for part in re.split(r'[,;.!?\n]',prompt):
                if (re.search(r'\b(?:age[ds]?|twenties|thirties|forties|fifties|sixties|years? old|youthful|beard|goatee|wrinkles?|brows?|eyes?|moles?|scars?|hair|chin|cheeks?|facial|face|topknot)\b',part,re.I)
                    and not re.search(r'\b(?:hold\w*|held|carry\w*|carri\w*|grab\w*|grip\w*|hands?|props?|arms?|lift\w*|wear\w*|with (?:a|an|the)|background|behind|beside|other|another|second|photograph\w*|live.action|2d|3d)\b',part,re.I)
                    and part.strip() not in base and len(part)<=120):
                    traits.append(part.strip())
            if traits:result+=' Facial appearance corrections: '+', '.join(dict.fromkeys(traits))+'.'
        result+=' Keep both empty hands visible and relaxed, plain backdrop. No handheld objects.'
    if style and style['medium']=='2d':
        result='Flat drawn shapes, graphic contours, layered color planes and painted shading. '+result
    return result
