"""Creative development for original shorts. All model decisions are saved in the run."""
import fcntl
import re
import time
from pathlib import Path
from .storage import Pending, read, write, key


def enabled(config):
    return config.get("industrial_production", {}).get("version") == "production_studio"


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def check_pitches(doc):
    rows = doc.get("pitches")
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError("Return exactly three pitches.")
    for row in rows:
        if not isinstance(row, dict) or not all(nonempty(row.get(k)) for k in ("title","choice","opposition","cost","opening","last_image")):
            raise ValueError("Every pitch needs its own choice, opposition, cost, opening and last image.")
        scene = row.get("key_scene")
        if not isinstance(scene, list) or len(scene) < 4 or not all(nonempty(beat) for beat in scene):
            raise ValueError("Write each key scene as at least four playable action or attributed dialogue lines.")
    for dim in ("choice","opposition","cost"):
        if len({re.sub(r"\W+","",r[dim]).casefold() for r in rows}) != 3:
            raise ValueError(f"The three {dim} fields repeat. Develop distinct alternatives.")
    return doc


def check_choice(result):
    if result.get("selected") not in ("A","B","C"):
        raise ValueError("Choose A, B, or C.")
    if not nonempty(result.get("reason")):
        raise ValueError("Give a concrete editorial reason.")
    if result.get("substantively_distinct") is not True and result.get("substantively_distinct") is not False:
        raise ValueError("Evaluate substantive differences.")
    checks = result.get("comparison")
    if not isinstance(checks,dict) or any(not nonempty(checks.get(k)) for k in ("choice","opposition","cost")):
        raise ValueError("Compare the three pitches on choice, opposition, and cost.")
    return result


def decisions(run):
    folder = Path(run)/"artifacts"
    pitches = read(folder/"production_pitches.json",{})
    return pitches, read(folder/"production_choice.json",{})


def choose(run, selection, digest):
    """Manual selection is allowed until the exact set has been committed."""
    folder = Path(run)/"artifacts"
    with (folder/"production_choice.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        options, current = decisions(run)
        if not options or digest != key(options) or selection not in ("A","B","C"):
            raise ValueError("The proposal set changed or is unavailable.")
        if current:
            if current["selected"] == selection:
                return current
            raise ValueError("Screenplay expansion has already committed a different choice.")
        review = read(folder/"production_pitch_review.json",{})
        if not review or not review.get("substantively_distinct"):
            raise ValueError("Editorial review has not cleared these proposals.")
        record = {"selected":selection,"origin":"user","set_id":digest,"editor":review}
        write(folder/"production_choice.json",record)
        return record


def develop(agent):
    options = agent.config.get("industrial_production",{})
    if not enabled(agent.config) or options.get("input_mode") != "original":
        return {}
    folder = agent.s.run/"artifacts"
    brief = {"setting":agent.source,"cast":list(agent.config["generation_contract"]["cast"]),
             "target_seconds":agent.config["target_seconds"]}
    prompt = """在同一给定设定、角色和预算中拟三种互斥但都成立的走向。不要仅换人名、道具、措辞。
每案写角色具体想做的选择、对方为什么合理地阻拦、付出什么不可退还的代价，并各试写同一关键局面：
各案让同一条线索落到不同人手里，或让合理的对手作出不同回应，以改变下一步。若不适合线索戏，就用一次让步或拒绝使局面改变。不要把尝试当成已经成功。用可拍的动作和实际普通话对话写成6–10行短戏，含转折与后果。无新发声角色。
JSON: {pitches:[{title,choice,opposition,cost,opening,last_image,key_scene:[一行动作或具名台词,...]}]}。"""
    prompt += "若原故事已规定桥段、数字、角色、对白、道具用途或结局，三案仅在尚未指定的行动策略和代价上变化，不能改写这些事实。"
    editorial = """作为剧本编辑盲读 A/B/C。逐项比较三案的行动选择、冲突机制和切身代价，判断是否有实质区别；
若两案只是改了措辞，substantively_distinct 必须 false。优先排除更换原设定、台词归属、数字线索或道具因果的方案。选最适合目标时长的一案，用一处试写中的动作或台词解释为何。
JSON {selected:"A|B|C",substantively_distinct:true或false,comparison:{choice,opposition,cost},reason}。"""
    previous = {}
    for attempt in (1,2):
        pitches=agent.artifact(f"production_options_{attempt}",lambda:agent.models.json(f"screenplay/pitches_{attempt}",prompt,
                         {**brief,**previous},max_tokens=4400,validate=check_pitches))
        review=agent.artifact(f"production_options_review_{attempt}",lambda:agent.models.json(f"screenplay/pitch_review_{attempt}",editorial,
                    {**brief,"anonymous_scenes":dict(zip("ABC",pitches["pitches"]))},max_tokens=1900,validate=check_choice))
        if review["substantively_distinct"]:
            break
        previous={"previous":pitches,"rewrite_feedback":review["comparison"]}
    else:
        from . import preparation
        if not preparation.enabled(agent.config) or options.get("selection")=="manual":
            raise Pending("Editorial review found the alternatives too similar twice.",status="needs_story_development")
        preparation.record(agent,'script','pitches','WARN','similar_alternatives',action='use_editor_choice')
    agent.artifact("production_pitches",lambda:pitches)
    agent.artifact("production_pitch_review",lambda:review)
    with (folder/"production_choice.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        record=read(folder/"production_choice.json",{})
        if not record and options.get("selection")!="manual":
            record={"selected":review["selected"],"origin":"editor","set_id":key(pitches),"editor":review}
            write(folder/"production_choice.json",record)
    if not record:
        agent.s.status('running',stage='awaiting_story_choice')
        while not record:
            agent.s.check_stop()
            time.sleep(2)
            record=read(folder/'production_choice.json',{})
    if record["set_id"]!=key(pitches):
        raise Pending("Choice belongs to an earlier proposal set.",status="needs_story_development")
    return {"selected_treatment":pitches["pitches"]["ABC".index(record["selected"])],
            "expansion_instruction":"The supplied story controls all specified decisions, lines, speakers, numeric clues, object states and ending. Use the selected pitch only to develop unspecified details. Discard any conflicting inventions.",
            "editing_reason":record["editor"]["reason"]}



def lock_lines(source,cast):
    """Optional source block. Do not infer speaker locks from narrative quotes."""
    block=re.search(r'(?ms)^【锁定对白】\s*$(.*?)^【对白结束】\s*$',source)
    if not block:return []
    seq=[]
    for line in block[1].strip().splitlines():
        if not line.strip():continue
        parts=re.split('[:：]',line,maxsplit=1)
        if len(parts)!=2 or parts[0].strip() not in cast or not parts[1].strip():
            raise ValueError('Expected registered role and literal words in locked dialogue: '+line[:80])
        seq.append((parts[0].strip(),parts[1].strip()))
    return seq

def preserve_lines(doc,locks):
    """One ordered occurrence per specified line. Other lines may be improvised."""
    if not locks:return doc
    from collections import Counter
    def norm(text):
        return re.sub(r'[\s，,。！？!?、…“”"；;：:]+','',text).casefold()
    def matched(row):
        return (row[0],norm(row[1]))
    expected=[matched(x) for x in locks]
    protected={t for k,t in expected}
    actual=[(x['speaker'],norm(x['text'])) for scene in doc['scenes'] for x in scene['dialogue']
            if norm(x['text']) in protected]
    if actual!=expected:
        miss=list((Counter(expected)-Counter(actual)).elements())
        extra=list((Counter(actual)-Counter(expected)).elements())
        raise ValueError('Copy the locked dialogue block verbatim once in order with exactly those speakers. '
            +'Missing/changed: '+str(miss[:5])+'; extra or wrongly assigned: '+str(extra[:5])
            +'. Keep each locked line separate from additional lines.')
    return doc
