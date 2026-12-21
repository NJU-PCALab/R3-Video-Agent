"""Project-bound display editions, projected from existing server-side delivery receipts."""
from __future__ import annotations

import json
import re


def _read(path):
    if path.is_symlink():
        return {}
    try:
        with path.open(encoding='utf-8') as f:
            row = json.load(f)
        return row if isinstance(row, dict) else {}
    except (OSError, ValueError):
        return {}


def _add(rows, register, root, receipt, label, kind, count=0, source='交付记录'):
    if not isinstance(receipt, dict):
        return
    video = receipt.get('path')
    digest = receipt.get('sha256')
    seconds = receipt.get('seconds')
    if (not isinstance(video, str) or not isinstance(digest, str)
            or not re.fullmatch('[0-9a-f]{64}', digest)
            or type(seconds) not in (int, float) or not 0 < seconds < 86400
            or any(x['digest'] == digest for x in rows)):
        return
    token = register(root, video)
    if token:
        rows.append({'label': label, 'kind': kind, 'video': token, 'seconds': seconds,
                     'clips': count if type(count) is int else 0, 'source': source, 'digest': digest})


def _recorded_delivery(rows, register, folder, *, label='原始成片', kind='master', count=0):
    dry = _read(folder / 'delivery/technical.json')
    mix = _read(folder / 'delivery/score/receipt.json')
    paired = (mix.get('status') == 'mixed' and dry.get('sha256') and
              mix.get('dry_sha256') == dry['sha256'] and mix.get('dry_path') == dry.get('path'))
    _add(rows, register, folder / 'delivery', dry, label + (' · 原生混音' if paired else ''), kind, count)
    if paired:
        _add(rows, register, folder / 'delivery/score', mix, label + ' · 配乐混音', 'scored', count,
             '配乐合成回执')


def editions(entry, summary, ops_root, register):
    rows = []
    if entry.case:
        return rows
    folder = entry.root
    if summary.get('final'):
        _recorded_delivery(rows, register, folder, label='交付成片',
                           count=summary.get('selected'))
    return rows
