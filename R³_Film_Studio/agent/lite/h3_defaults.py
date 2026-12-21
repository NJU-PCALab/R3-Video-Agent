"""Bind a private sampling profile to a production run."""
from contextlib import contextmanager
from pathlib import Path
from .storage import read, write

@contextmanager
def new_run_config(config, run=None):
    effective = dict(config, post_score=False)
    if effective.get('editing_policy'):
        effective['editing_policy'] = dict(config['editing_policy'], background_music='none')
    if config.get('industrial_production', {}).get('multishot'):
        effective.setdefault('shooting_director', True)
        effective.setdefault('director_handoff', True)
    if run is not None:
        snapshot = Path(run) / 'h3.runtime.yaml'
        write(snapshot, read(Path(config['h3_config']), required=True))
        effective['h3_config'] = str(snapshot)
    yield effective
