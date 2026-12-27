"""Locate native audio worth replaying after a 24 fps edit. No edited transcript."""


def _windows(rows, duration, words=False):
    if rows is None or (words and rows == []):
        return 'missing', []
    if not isinstance(rows, list):
        return 'invalid', []
    valid = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = row.get('text') if words else ''
        if words and (not isinstance(text, str) or not text.strip()):
            continue
        pair = row.get('timestamp') if words else (row.get('start'), row.get('end'))
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        start, end = pair
        if type(start) in (int, float) and type(end) in (int, float) and 0 <= start < end <= duration:
            valid.append((start, end, text.strip()))
    if len(valid) != len(rows) or any(a[0] > b[0] for a, b in zip(valid, valid[1:])):
        return ('partial' if valid else 'invalid'), valid
    return 'measured', valid


def review_audio(evidence, spans, frames):
    """Compare source seconds to half-open retained frame ranges. Cues are estimates."""
    e = evidence if isinstance(evidence, dict) else {}
    intervals = []
    for a, b in spans:
        if not (type(a) is type(b) is int and 0 <= a < b <= frames) or (intervals and a < intervals[-1][1]):
            raise ValueError('Expected ordered, non-overlapping native frame ranges')
        if intervals and a == intervals[-1][1]:
            a = intervals.pop()[0]
        intervals.append((a, b))
    if not intervals:
        raise ValueError('Expected at least one retained frame range')
    cuts = [f for span in intervals for f in span if 0 < f < frames]
    word_status, words = _windows(e.get('words'), frames / 24, words=True)
    vad_status, vad = _windows(e.get('vad'), frames / 24)
    if word_status == 'measured' and isinstance(e.get('text'), str):
        # Some legacy chunk lists stop early. Compare native ASR to itself only.
        def units(line):
            return ''.join(c for c in line.casefold() if c.isalnum())
        if units(e['text']) != units(''.join(t for _, _, t in words)):
            word_status = 'partial'
    flags, events = [], []

    def cue(kind, frame=None, text=''):
        if kind not in flags:
            flags.append(kind)
        if frame is not None:
            event = dict(kind=kind, at_frame=frame)
            if kind == 'word_cut':
                # A first word can start at 0 in ASR despite a long silent lead-in.
                crossing = any(a < frame / 24 < b for a, b, _ in vad)
                event['voice_at_cut'] = crossing if crossing or vad_status == 'measured' else None
            if text:
                event['text'] = text[:24]
            events.append(event)

    # Compare in seconds. Rounding ASR or VAD to frames hides sub-frame cuts.
    for kind, windows in [('word', words), ('speech', vad)]:
        for start, end, text in windows:
            for frame in cuts:
                if start < frame / 24 < end:
                    cue(kind + '_cut', frame, text)
            kept = [(max(start, a/24), min(end, b/24)) for a, b in intervals
                    if start < b/24 and end > a/24]
            if not kept:
                cue(kind + '_removed', int(start * 24), text)
            elif kind == 'word' and vad_status == 'measured' and not any(
                    x < b and y > a for x, y in kept for a, b, _ in vad):
                cue('word_without_voice', int(kept[0][0] * 24), text)

    if cuts and (vad_status != 'measured' or
                 (word_status != 'measured' and (e.get('text') or e.get('planned_words') or vad))):
        cue('timing_unknown')
    events.sort(key=lambda item: (not item['kind'].endswith('_cut'), item['at_frame']))
    result = dict(words=word_status, vad=vad_status, flags=flags, events=events[:8])
    if len(events) > 8:
        result['more'] = len(events) - 8
    return result
