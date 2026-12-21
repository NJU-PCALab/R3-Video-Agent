"""Derive playable, lossless dialogue occurrences from a screenplay scene."""

import re


_PAUSE = re.compile(
    r'(?:[。！？!?；;，、：…]|(?<![A-Za-z0-9])[,.:]|[,.:](?![A-Za-z0-9]))+'
    r'''[”’」』）)\]"']*\s*'''
)
_LATIN_GAP = re.compile(r'(?<=[A-Za-z0-9])\s+(?=[A-Za-z0-9])')
_SENTENCE_END = frozenset('。！？.!?…')
_CLAUSE_END = frozenset('；;：:')


def _breaks(text):
    for match in _PAUSE.finditer(text):
        end = match.end()
        if end == len(text):
            continue
        pause = match.group()
        weight = 0 if _SENTENCE_END.intersection(pause) else 1 if _CLAUSE_END.intersection(pause) else 2
        yield end, weight


def _best_partition(line, estimate, limit, positions):
    text = line['text']
    weights = {0: 0, len(text): 0, **positions}
    offsets = sorted(weights)
    best = {len(text): ((0, 0, 0.0), ())}
    for index in range(len(offsets) - 2, -1, -1):
        begin = offsets[index]
        for end in offsets[index + 1:]:
            part = text[begin:end]
            seconds = estimate({**line, 'text': part})
            if seconds > limit:
                break
            if end not in best or not any(ch.isalnum() for ch in part):
                continue
            (count, weight, imbalance), remaining = best[end]
            score = (count + 1, weight + weights[end], imbalance + seconds * seconds)
            if begin not in best or score < best[begin][0]:
                best[begin] = (score, (part, *remaining))
    return best.get(0, (None, ()))[1]


def partition(scene, line_seconds, limit):
    """Return a scene and original-to-derived IDs without changing literal dialogue.

    ``limit`` is the seconds available to speak a single occurrence. The caller
    reserves any audio lead and performance time before calling this function.
    """
    derived = []
    source_ids = []
    changed = False
    for number, line in enumerate(scene['dialogue'], 1):
        source_text = line['text']
        if line_seconds(line) <= limit:
            parts = (source_text,)
        else:
            pauses = dict(_breaks(source_text))
            parts = _best_partition(line, line_seconds, limit, pauses)
            if not parts:
                gaps = {match.end(): 3 for match in _LATIN_GAP.finditer(source_text)}
                parts = _best_partition(line, line_seconds, limit, {**gaps, **pauses})
            if len(parts) < 2:
                raise ValueError(f'Screenplay line {number} exceeds {limit:g}s and has no playable literal break.')
            changed = True
        first = len(derived) + 1
        derived.extend(line if len(parts) == 1 else {**line, 'text': part} for part in parts)
        source_ids.append(tuple(range(first, first + len(parts))))
    return ({**scene, 'dialogue': derived} if changed else scene), source_ids
