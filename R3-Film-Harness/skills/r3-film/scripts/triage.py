"""Rank native takes for attention. A sample is never an acceptance verdict."""
from collections import Counter
from difflib import SequenceMatcher
import math
import re
import unicodedata

from review import possible_spoken_direction


def _units(text):
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    # Normalize ordinary counts through 99. Keep larger / ambiguous numbers visible.
    def number(match):
        n=int(match[0])
        digits='零一二三四五六七八九'
        if n<10: return digits[n]
        return (digits[n//10] if n>=20 else '')+'十'+(digits[n%10] if n%10 else '')
    text=re.sub(r'(?<![0-9.])(?:[1-9][0-9]?|0)(?![0-9.])',number,text)
    return re.findall(r"[\u3400-\u9fff]|[a-z]+(?:'[a-z]+)?|\d+|[^\W\d_]", text)


def _excerpt(tokens):
    return " ".join(tokens[:10]) if any(t.isascii() for t in tokens) else "".join(tokens[:16])


def _repeat(expected, heard):
    # Count the same window on both sides so planned repetition is allowed.
    width = min(4, len(expected))
    if width < 2:
        return
    def windows(tokens):
        return Counter(tuple(tokens[i:i+width]) for i in range(len(tokens)-width+1))
    planned = windows(expected)
    for phrase, count in windows(heard).items():
        if count > max(1, planned[phrase]):
            return _excerpt(phrase)


def _words(expected, heard, report):
    unexpected = Counter(heard) - Counter(expected)
    latin = [t for t in unexpected if re.match('[a-z]', t)]
    if latin and (not expected or any(re.match('[\u3400-\u9fff]', t) for t in expected)):
        report("unexpected_english", "Unplanned Latin words: " + _excerpt(latin))
    if not expected:
        if heard:
            report("unplanned_speech", "No dialogue planned. ASR: " + _excerpt(heard))
        return
    if not heard:
        report("empty_asr", "Dialogue planned, no words decoded")
        return
    repeated = _repeat(expected, heard)
    if repeated:
        report("repeat", "Extra occurrence in ASR: " + repeated)

    # ASR spelling differences, especially Chinese names, do not prove misreads.
    extra, missing, changes = [], [], []
    for op, i, j, k, l in SequenceMatcher(None, expected, heard, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        a, b = expected[i:j], heard[k:l]
        if op == "insert":
            extra.extend(b)
        elif op == "delete":
            missing.extend(a)
        else:
            changes.append((a, b))
    def critical(terms):
        return any(t in set("不没别无未昨今明前后左右零一二三四五六七八九十百千万亿两") or t.isdigit() for t in terms)

    for code, terms in (("extra_words", extra), ("missing_words", missing)):
        if terms:
            # A missing syllable inside a line can change its sense. Keep common
            # isolated filler / erhua differences visible but below that priority.
            minor = len(terms) == 1 and terms[0] in {"儿", "啊", "呀", "嗯", "哦"}
            report(code, "ASR difference: " + _excerpt(terms), not minor)
    if changes:
        n = sum(max(len(a), len(b)) for a, b in changes)
        changed = ", ".join(_excerpt(a) + " → " + _excerpt(b) for a, b in changes[:2])
        report("word_change", changed, n >= 3 or any(critical(a + b) for a, b in changes))


def _cuts(prompt, observed, report):
    # Only actual instruction headers count. Asset declarations also mention [Shot n].
    headers = re.findall(r"(?m)^\[Shot (\d+)\][ \t]*(.*)$", prompt)
    planned = []
    for number, line in headers:
        if number == "1":
            continue
        match = re.match(r"At (\d+):(\d+(?:\.\d+)?)", line)
        if match:
            planned.append(60 * int(match[1]) + float(match[2]))
    if not headers or len(planned) != len(headers)-1:
        report("cut_plan_unknown", "Missing shot header or target cut time")
    if not isinstance(observed, list) or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in observed):
        report("cuts_unknown", "No usable cut measurements")
    elif headers and len(planned) == len(headers)-1:
        comparison = f"Planned {planned} vs scene changes {sorted(observed)}"
        if len(planned) != len(observed):
            report("cut_count", comparison)
        elif any(abs(a-b) > 0.8 for a, b in zip(planned, sorted(observed))):
            report("cut_timing", comparison)


def assess(binding, evidence, facts=None):
    """Return offline review cues from a compiled binding and inspect output."""
    flags, details = [], []
    urgent = False

    def report(code, message, review=True):
        nonlocal urgent
        urgent = urgent or review
        flags.append(code)
        details.append(message[:150])

    evidence = evidence or {}
    prompt = binding.get("prompt", "")
    expected = _units(" ".join(row[2] for row in binding.get("dialogue", [])))
    if "planned_words" in evidence and evidence["planned_words"]!=binding.get("dialogue",[]):
        report("plan_mismatch", "Inspection and current take have different planned lines or speakers")
    spoken, vad = evidence.get("text"), evidence.get("vad")
    if not isinstance(spoken, str):
        report("missing_asr", "No transcript measurement")
    if not isinstance(vad, list):
        report("missing_vad", "No speech activity measurement")
    elif not vad:
        if expected:
            report("no_voice", "Dialogue expected but no speech activity detected")
        if isinstance(spoken, str) and spoken.strip():
            report("asr_without_voice", "Check silent ASR before trusting: " + spoken.strip(), bool(expected))
    elif any(not isinstance(t, dict) or any(type(t.get(k)) not in (float,int) or not math.isfinite(t[k])
             for k in ("start","end")) or not 0<=t["start"]<t["end"] for t in vad):
        report("invalid_vad", "Invalid speech activity window")
    elif not expected and (not isinstance(spoken, str) or not _units(spoken)):
        report("unplanned_activity", "Voice activity on a no-dialogue take")
    if isinstance(spoken, str) and vad != []:
        _words(expected, _units(spoken), report)
        leaks = possible_spoken_direction(prompt, evidence)
        if leaks:
            report("direction_leak", "Prompt/ASR overlap: " + leaks[0])
    _cuts(prompt, evidence.get("possible_cuts"), report)
    facts = facts or {}
    duration, target = facts.get("video_seconds") or facts.get("duration"), binding.get("seconds")
    # Small tails are common on native H3 takes. Shortfalls can truncate speech.
    if isinstance(duration, (int, float)) and isinstance(target, (int, float)) and abs(duration-target) > 0.5:
        report("duration", f"Planned {target}s vs media {duration}s", duration < target or duration-target > 1)
    return dict(flags=flags, details=details, priority="review" if urgent else "sample")
