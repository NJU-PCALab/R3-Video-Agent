"""Timing and dialogue ownership for brisk, dialogue-led shorts."""
import re


def rehearsal(seconds):
    # A measurable brief for the first draft, not a request to pad the ending.
    return f"""
本次是有对白的快节奏短片。按 {seconds:g} 秒实读排戏。梗概不是台词清单，
锁定台词以外也要让双方当场交涉。用约 {round(seconds*2.65)} 个汉字的实际口语
（只数 dialogue.text），约 {max(3,round(seconds/4.7))} 轮短句做排演预算。
别用长独白完成字数。每约 12 秒应有新的试探、证据、让步或反击。每场动作中
写明谁看见什么，接着做了什么。可用打断、抢答、错答和回扣；不要重复说同一件事。
第一句与触发动作同时发生。给出每场真实 seconds。一个 45 秒的对手戏通常需要
约 10 句、115 字左右，短句和长句错开。单句尽量不超过 26 个汉字。
推进不足就把时间让给有阻力的决定。结局在选择得到可见后果时立即收住，
不要用重复空镜补时长。计时器、倒数、物理支撑、循环中物品是否留存必须讲得通。
如有明确的原作约束，优先遵守。只在 text 写实说的话。delivery 限简短语气。
"""


def notes(draft, target, clock):
    from .production_board import line_seconds
    details=[]
    for n,scene in enumerate(draft['scenes'],1):
        lines=scene['dialogue']
        read=sum(line_seconds(x) for x in lines)
        details.append(dict(scene=n, turns=len(lines),read_s=round(read,2),
                            longest_s=round(max((line_seconds(x) for x in lines),default=0),2)))
    value=clock.get('dialogue_fraction',0)
    shortfall=max(0,round((.57-value)*target*4.5))
    return {**clock,'reading_by_scene':details,'target_s':target,
            'revision':(f'仍缺约 {shortfall} 个汉字的有效对话，拆成多次有代价的进退。不能只改 seconds 或把一句拆开。'
                        if value<.44 else '优先删除重复信息，给行动和反应留下必要的时间。')}


def assess(report,clock):
    result=dict(report)
    if result.get('verdict')=='PASS' and (clock.get('rewrite') or result.get('issues')):
        result.update(verdict='REVISE',model_verdict='PASS')
    if clock:result['timing_note']=clock
    return result


SCRIPT_NOTE = """
逐场写完整可说的对白，开场两句就发生冲突，别先讲背景。先行动，等对方被迫回应，再改变策略。
纸面证据和人物记忆分开。若时间会回到原点，除非原设明确允许，物件不会跨轮累积。
用当下可验证的一件东西引出记忆。不可凭空增加多张凭据。倒计时只在最后的动作开始前启动。
启动后不能再安排成段对话。结尾让动作兑现，不要再把已知线索和主旨重复说一遍。
说话时长按实读计算，第一句宜短；每句尽量不超过24字，不适合一口气说的长句让对手截断，锁定原句除外。
普通话片避免无必要的外文缩写。优先遵循原始语言和对白要求。
"""


def continuity_clock(script,source):
    from .production_board import line_seconds
    # Flag possible conflicts for the editor. No rewriting of source dialogue.
    loop=re.search(r'重置|时间(?:重来|循环|回溯)|同一天|每次.{0,12}重来',source)
    keeps=re.search(r'跨轮保留|可(?:以)?带回|不随.{0,8}重置|物品.{0,6}保留|不会重置',source)
    out=[]
    for n,s in enumerate(script['scenes'],1):
        lines=s['dialogue']
        act=s['action']
        if loop and not keeps and re.search(r'(?:[二两三四五六七八九十几多]|[2-9]\d*)[张份封枚本个叠].{0,14}(?:凭|票|单据|信封|收据|存根|日记)',act):
            out.append([n,'核对实物跨轮累积的依据，若无原作许可，用当轮的一件证据和人物记忆完成揭露。'])
        for i,line in enumerate(lines):
            text=line['text']
            if re.search(r'倒[计记]时.{0,6}(?:快到|快完|开始了)|(?:还剩|就剩|只剩|还有)[一二两三四五六七八九\d]秒',text):
                after=sum(line_seconds(x) for x in lines[i+1:])
                if after>4:
                    out.append([n,f'第{i+1}句提示倒计时将到，后面还有{after:.1f}秒话。先完成争执，最后启动。'])
            if re.search(r'普通话',source) and re.search('[a-zA-Z]{3,}',text) and text not in source:
                out.append([n,f'第{i+1}句使用非指定英文，优先改成自然口语。'])
    return out


def full_clock(script,source,target,clock):
    clock=notes(script,target,clock)
    gaps=continuity_clock(script,source)
    if gaps:
        clock.update(chronology=gaps,rewrite=True)
    return clock


def final_pass(draft,source,clock):
    """Check hard reveal order and first/last beat instructions before spending the last rewrite."""
    evidence=dict(clock)
    findings=list(evidence.get('chronology',[]))
    scenes=draft['scenes']
    if re.search(r'重置|时间(?:重来|循环|回溯)|同一天|每次.{0,12}重来',source) and not re.search(
            r'跨轮保留|可(?:以)?带回|不随.{0,8}重置|物品.{0,6}保留|不会重置',source):
        for i,scene in enumerate(scenes,1):
            if re.search(r'(?:一叠|一摞|一沓|一堆|一把|几张|好些|厚厚).{0,12}(?:票|凭证|票根|单据|信件|物证)',scene['action']):
                findings.append([i,'删除跨轮累积的实物。人物可以记住，物件只有当轮一件。按原梗概先后，只有不可逆转时才交底。把此前的坦白改成试探与回避，前面不得泄底，保住交锋密度。'])
    end=scenes[-1]
    if re.search(r'(?:一瞬|瞬间|一刻|当场|一刹那)(?:定格|就|直接)?(?:结束|切黑|收尾)|结尾停在',source):
        if len(end['dialogue'])>1:
            findings.append([len(scenes),'倒排最后一个落点。指定瞬间即结束，所有对话应在该动作前。删除事后评论与预知结果的话。倒数只可在最后一个动作段中启动，不提前闪灯。用此前的误会和反击替代事后对白。'])
    if re.search(r'(?:最后|结尾).{0,10}用.{0,4}动作',source):
        if any(re.search(r'要的.{0,6}不是|为的.{0,5}不是|我要.{0,5}清白|我图的|为了.{0,3}尊严',x['text']) for x in end['dialogue'][-3:]):
            findings.append([len(scenes),'原作要求用动作结尾。撤掉总结主题的台词，把话留在谈判里。用取走与留下、接受与拒绝的具体选择传意。不要再说出主题。'])
    if findings:
        evidence.update(rewrite=True,chronology=findings,required_fixes=[row[1] for row in findings])
    return evidence


def strengthen(agent,draft,review,validate):
    """One last indexed table read on a sparse rewrite. No free replacement of locked text."""
    from copy import deepcopy
    from .short_form import check
    from .storage import Unavailable
    target=agent.config['target_seconds']
    old=check(draft,target)
    missing=max(1,round((.565-old['dialogue_fraction'])*target*4.5))
    blocks=max(1,round(missing/30))
    prompt=f"""你是拍摄前围读编剧。定稿的因果顺序和原句已锁定。请插入约 {blocks} 次交锋，共补 {missing} 至 {missing+30} 个汉字的有效对白，每次交锋两到三句，合计约三十字。
禁止给原本没有台词的场次加台词。针对审稿中缺失的回应，先补足动机。每组在原句之间形成完整的新交锋，检查相邻原句，不能在角色知情之前让对方泄底，不能重复下文已有的逼问，不要打断问答。每组让一方试探、质疑、抬价或故意误会，另一方必须拿出证据或承担代价。补足选择的动机和伏笔。保持口语，别复述观众已知的信息。
只用原场出现的两人。不得揭穿尚未揭示的秘密。让真正的选择发生在转折之后。不要加新道具，不要多次启动计时。倒数之前完成交锋。结尾必须停在原作要求的最后一个动作。请前中段多加，尾声有足够对白就不要加。给不合理的动作或缺失的铺垫补写完整 action，保留原有结果及道具物理状态。没有必要则不改动作。动作不含台词。
只返回 JSON 对象，示意 {{"insertions":[{{"scene":1,"after":2,"lines":[{{"speaker":"甲","text":"这回又想糊弄谁？","delivery":"急"}},{{"speaker":"乙","text":"你先看清楚。","delivery":"冷静"}}]}}],"actions":[{{"scene":1,"action":"全场可见动作"}}]}}。scene 是从1开始的场次，after 是在原场第几句话之后插入，第2场起可用0在开头插入，第1场只能在第2句或更后面插入。每条台词是具名 JSON 对象，严禁使用数组表达一条台词。text 只能放人物真正说出口的原话。delivery 只用一到六字语气，绝不写台词。不得覆盖原台词、不得紧接结局动作后再开口。"""
    def decode(doc):
        result=deepcopy(draft)
        scenes=result['scenes']
        items=doc.get('insertions')
        if not isinstance(items,list) or not items:raise ValueError('Missing exchanges.')
        patches=doc.get('actions',[])
        if not isinstance(patches,list):raise ValueError('Use an array of revised actions.')
        def number(item):
            n=item.get('scene') if isinstance(item,dict) else None
            if type(n)!=int or not 1<=n<=len(scenes):raise ValueError('Use existing scene numbers.')
            return n
        changed=set()
        for item in patches:
            n=number(item)
            if n in changed or not isinstance(item.get('action'),str) or not item['action'].strip():raise ValueError('One complete action per revised scene.')
            # The table read can suggest business for actors, never replace the causal action.
            prior=scenes[n-1]['action'].strip()
            note=item['action'].strip()
            if note!=prior and note not in prior:
                scenes[n-1]['blocking_detail']=note
            changed.add(n)
        seen={l['text'].strip() for s in scenes for l in s['dialogue']}
        by={}
        for item in items:
            n=number(item);j=item.get('after');lines=item.get('lines')
            base=scenes[n-1]['dialogue']
            if type(j)!=int or not (0<=j<=len(base)) or (n==1 and j<min(2,len(base))):
                raise ValueError('Use a valid original one-based position after the opening exchange.')
            if not isinstance(lines,list) or not lines:raise ValueError('Insert a real exchange.')
            actors={l['speaker'] for l in base}
            for row in lines:
                speaker,text,delivery=keyed_line(row,actors)
                if text.strip() in seen:raise ValueError('Do not repeat an existing line.')
                seen.add(text.strip())
                by.setdefault((n,j),[]).append(dict(speaker=speaker,text=text,delivery=delivery))
        for (n,j),lines in sorted(by.items(),reverse=True):
            scenes[n-1]['dialogue'][j:j]=lines
        result=validate(result)
        new=check(result,target)
        if not .50<=new['dialogue_fraction']<=.70 or continuity_clock(result,agent.source):
            raise ValueError('Use natural Mandarin exchanges without timer conflict. Aim for 55% spoken time; measured '+str(new['dialogue_fraction']))
        return result
    try:
        return agent.models.json('screenplay/table_read',prompt,dict(source=agent.source,draft=draft,review=review),
                                 max_tokens=9000,validate=decode)
    except Unavailable as exc:
        if not str(exc).startswith('Three retained model-structure replies require attention: screenplay/table_read:'):raise
        agent.s.warning('screenplay/table_read',str(exc))
        return draft



def keyed_line(row,actors):
    if not isinstance(row,dict):
        raise ValueError('Line arrays can invert performance and literal words. Use named speaker, text and delivery fields.')
    speaker=row.get('speaker')
    text=row.get('text')
    delivery=row.get('delivery','')
    if not isinstance(speaker,str) or speaker not in actors:
        raise ValueError('Use original scene speakers.')
    if (not isinstance(text,str) or not text.strip() or re.search(r'[（）()]',text)
            or not isinstance(delivery,str) or len(delivery)>12 or re.search(r'[?。！!？：“”]',delivery)
            or re.fullmatch(r'[\u4e00-\u9fa5]{1,5}[：:].*',text)):
        raise ValueError('Use speech in text; a short performance cue only in delivery. No parenthetical directions or role prefixes.')
    return speaker,text,delivery


def drop_optional_blocking(script):
    from copy import deepcopy
    result=deepcopy(script)
    for scene in result['scenes']:
        scene.pop('blocking_detail',None)
    return result


def evidence_review(agent,draft,locks,report,*,recheck=False):
    """Separate missing required lines from an editor's impression of dialogue density."""
    from .production_story import preserve_lines
    from .short_form import check
    preserve_lines(draft,locks)
    ledger=[{'scene':n,'line':i,'speaker':l['speaker'],'text':l['text']}
            for n,s in enumerate(draft['scenes'],1) for i,l in enumerate(s['dialogue'],1)]
    clock=full_clock(draft,agent.source,agent.config['target_seconds'],check(draft,agent.config['target_seconds']))
    if clock.get('rewrite'):return report
    if not locks or not recheck and not any(word in str(report.get('issues')) for word in
             ('遗漏','缺少锁定','漏掉','锁定对白','漏说','漏了','missing','omitted')):return report
    # The model has no authority to overrule a failed deterministic check.
    def adjudicate(doc):
        if doc.get('verdict') not in ('PASS','FAIL') or not isinstance(doc.get('issues'),list) or not doc.get('reason'):
            raise ValueError('Return a verdict, reason, and list of unresolved defects.')
        if doc['verdict']=='PASS' and doc['issues']:raise ValueError('Keep unresolved issues under FAIL.')
        return doc
    return agent.models.json('screenplay/spatial_audit' if recheck else 'screenplay/lock_audit',
        '独立复核这份短片剧本。逐条核对上次声称的错误。台词账本来自本次剧本，宿主已逐句校对锁定台词和说话人。'
        '请核实主张是否与实际条目冲突。逐场检查因果、空间、人物动机、提醒、揭示顺序和表演余量。'
        '遵守原作指定的无对白场。对白时长是排演参考，不以字数判定。区分个人偏好和实际缺陷。'
        '凡有实质性问题必须 FAIL 并给场号及证据，不得因账本吻合自动通过。仅当无须强制修改才 PASS。'
        '只返回 JSON {verdict:PASS|FAIL,reason:逐条核查记录,issues:未解决的实质问题列表}。',
        dict(source=agent.source,screenplay=draft,ledger=ledger,claims=report.get('issues'),
             clock={k:clock[k] for k in ('reading_by_scene','inspect','target_s') if k in clock}),
        provider=agent.config.get('studio_routes',{}).get('writer','doubao'),max_tokens=4000,validate=adjudicate)


def spatial_revision(agent,draft,report):
    """One scoped blocking correction. No speaker, dialogue or timing edits."""
    from copy import deepcopy
    numbers={int(n) for n in re.findall(r'第\s*([0-9]+)\s*场',str(report['issues']))}
    def apply(doc):
        patches=doc.get('patches')
        if not isinstance(patches,list) or not patches:raise ValueError('Provide a physical correction.')
        result=deepcopy(draft)
        seen=set()
        for patch in patches:
            n=patch.get('scene')
            action=patch.get('action')
            if type(n)!=int or not 1<=n<=len(draft['scenes']) or n not in numbers or n in seen:
                raise ValueError('Only the flagged scene numbers can be corrected, once each.')
            if not isinstance(action,str) or not action.strip() or action==draft['scenes'][n-1]['action']:
                raise ValueError('Supply the revised visible blocking.')
            result['scenes'][n-1]['action']=action
            seen.add(n)
        return result
    def validate(d):
        apply(d)
        return d
    doc=agent.models.json('screenplay/spatial_revision',
       '你负责场面调度。只修复复审指出的空间、视线、先后和知情范围问题。明确每人看得见什么、何时看不见，'
       '不给角色增加原作没有的信息，不要让观众提前知道秘密。遵守原作，保留时长、对白、静默和音效。'
       '只返回 JSON {"patches":[{"scene":1,"action":"该场完整替换动作"}]}，场号从1开始，只修改指出的场。',
       dict(source=agent.source,script=draft,issues=report['issues'],allowed=sorted(numbers)),
       provider=agent.config.get('studio_routes',{}).get('writer','doubao'),max_tokens=3000,validate=validate)
    return apply(doc)
