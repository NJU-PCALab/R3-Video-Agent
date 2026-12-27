"""Read a screenplay in playback order. All timings and story links are plans."""
import math


def _text(x):
    return isinstance(x, str) and bool(x.strip())


def _names(x):
    return isinstance(x, list) and all(map(_text, x))


def _mapping(x, check):
    return isinstance(x, dict) and all(_text(k) and check(v) for k, v in x.items())


def _seconds(x):
    return type(x) in (float, int) and 0 < x < math.inf


FIELDS = {
    'goal': _text, 'change': _text, 'event': _text, 'because': _names,
    'opens': _names, 'pays': _names, 'rehearsed_s': _seconds,
    'reveals': lambda x: _mapping(x, _names), 'uses': lambda x: _mapping(x, _names),
    'in': lambda x: _mapping(x, _text), 'out': lambda x: _mapping(x, _text),
}


def preview(film, focus=None):
    """Keep context across clips even when showing only one clip and its links."""
    clips, links, revisit = [], [], []
    events, promises, knowledge, state, ends = {}, {}, {}, {}, {}
    total_ms = line_ms = lines = annotated = 0

    def visible(at):
        return focus is None or at.partition('.')[0] == focus

    def check(at, reason, **detail):
        if visible(at) or ('source' in detail and visible(detail['source'])):
            revisit.append(dict(at=at, check=reason, **detail))

    def link(source, kind, **detail):
        if source is None:
            check(at, 'no_prior_' + kind, **detail)
        elif visible(at) or visible(source):
            links.append(dict(source=source, at=at, kind=kind,
                              gap_s=(start_ms - ends[source]) / 1000, **detail))

    for clip in film['clips']:
        cid = clip['id']
        row = dict(id=cid, beat=clip.get('beat', ''), intent=clip.get('intent', ''), shots=[])
        if focus == cid:
            row['sound'] = clip.get('sound', '')
        elapsed = 0
        start_ms = total_ms
        for i, shot in enumerate(clip['shots'], 1):
            at = f'{cid}.{i}'
            if not _seconds(shot['s']):
                raise ValueError(f'{at}: invalid shot duration')
            elapsed += shot['s']
            # Use the same within-clip millisecond boundaries as the shot compiler.
            ends[at] = total_ms + round(elapsed * 1000)
            words = shot.get('lines', [])
            lines += len(words)
            if words:
                line_ms += ends[at] - start_ms
            entry = dict(at=at, span_s=[start_ms / 1000, ends[at] / 1000],
                         speakers=[line[0] for line in words])
            if focus == cid:
                entry.update(view=shot.get('view', ''), lines=words)

            raw, note = shot.get('story', {}), {}
            if not isinstance(raw, dict):
                check(at, 'invalid_field', field='story')
                raw = {}
            for key, value in raw.items():
                if key in FIELDS and FIELDS[key](value):
                    note[key] = value
                else:
                    check(at, 'invalid_field', field=key)
            if note:
                entry['story'] = note
                annotated += 1
            if visible(at):
                row['shots'].append(entry)
            if note.get('rehearsed_s', 0) > shot['s']:
                check(at, 'rehearsal_over', extra_s=round(note['rehearsed_s'] - shot['s'], 3))

            # Read dependencies before recording outcomes. A camera view, a voice
            # or a production dependency alone doesn't establish anyone's knowledge.
            for event in note.get('because', []):
                link(events.get(event), 'event', event=event)
            for name in note.get('pays', []):
                link(promises.pop(name, None), 'setup', promise=name)
            for fact, people in note.get('uses', {}).items():
                for who in people:
                    link(knowledge.get((fact, who)), 'witness', fact=fact, who=who)
            for item, expected in note.get('in', {}).items():
                source, value = state.get(item, (None, None))
                if source and value != expected:
                    check(at, 'state_change', source=source, item=item, previous=value, expected=expected)
                else:
                    link(source, 'state', item=item, value=expected)

            if 'event' in note:
                event = note['event']
                if event in events:
                    check(at, 'duplicate_event', event=event, source=events[event])
                else:
                    events[event] = at
            for name in note.get('opens', []):
                promises.setdefault(name, at)
            for fact, people in note.get('reveals', {}).items():
                for who in people:
                    knowledge.setdefault((fact, who), at)
            for key, value in note.get('out', {}).items():
                state[key] = at, value
            start_ms = ends[at]
        total_ms = start_ms
        if focus is None or focus == cid:
            clips.append(row)

    if focus is not None and not clips:
        raise ValueError('Unknown clip')
    for name, at in promises.items():
        check(at, 'open_promise', promise=name)
    timing = dict(planned_s=total_ms / 1000, target_s=film.get('target'),
                  shots=len(ends), annotated=annotated, lines=lines,
                  line_window_s=line_ms / 1000, no_line_s=(total_ms - line_ms) / 1000)
    return dict(timing=timing, clips=clips, links=links, revisit=revisit)



def turns(film):
    """Read an authored board in viewing order, including non-linear stories."""
    report = preview(film)
    shots = [s for c in report['clips'] for s in c['shots']]
    by_id = {s['at']: s['span_s'] for s in shots}
    setup_links = [link for link in report['links'] if link['kind'] == 'setup']
    questions = [dict(question=k['promise'], opened=k['source'], paid=k['at'],
                      span_s=[by_id[k['source']][0], by_id[k['at']][1]])
                 for k in setup_links]
    for item in report['revisit']:
        if item['check'] == 'open_promise':
            questions.append(dict(question=item['promise'], opened=item['at'], paid=None,
                                  span_s=[by_id[item['at']][0], None]))
    questions.sort(key=lambda x: x['span_s'][0])
    changes, first, silent = [], {}, []
    start = None
    first_line = None
    for shot in shots:
        at = shot['at']
        note = shot.get('story', {})
        point = dict(at=at, span_s=shot['span_s'])
        if shot['speakers']:
            if first_line is None:
                first_line = point
            if start is not None:
                silent.append([start, shot['span_s'][0]])
                start = None
        elif start is None:
            start = shot['span_s'][0]
        if 'change' in note:
            changes.append(dict(point, change=note['change']))
        for fact, people in note.get('reveals', {}).items():
            for viewer in people:
                first.setdefault(fact, {}).setdefault(viewer, point)
    if start is not None:
        silent.append([start, report['timing']['planned_s']])
    # The annotation applies within the shot. Never invent exact delivery times.
    return dict(scope='plan', timing=report['timing'], first_line_window=first_line,
                no_dialogue_windows_s=silent, questions=questions,
                first_disclosure=first, changes=changes, revisit=report['revisit'])
