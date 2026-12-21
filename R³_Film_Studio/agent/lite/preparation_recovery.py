"""Re-enter an idempotent preparation stage under the original runner lock."""
import time
from .preparation import enabled
from .storage import Pending, read, write, key, sha

# These states prove either no dispatch or a retained terminal result.
# Uncertain API charges, ownership loss, missing evidence and STOP never retry.
WAITS = frozenset(('awaiting_resource','awaiting_shared_lock','awaiting_worker_exit'))
DELAYS = (60,120,240)
TOTAL = 9


def before_video(store):
    return not (store.data.get('selected') or store.data.get('candidates') or
                (store.run/'report.json').exists() or
                any((store.run/'media/videos').rglob('submitted.json')))


def run(store, config, invoke, *, sleep=time.sleep):
    if not enabled(config) or config.get('selective_repair'):
        return invoke(store)
    path = store.run/'preparation_recovery.json'
    lineage = key([config.get('framework_release'), config.get('source_text_sha256'),
                   config.get('studio_validate_only'),config.get('studio_full_preflight')])
    ledger = read(path,{'lineage':lineage,'attempts':{}})
    if not isinstance(ledger, dict) or ledger.get('lineage') != lineage:
        raise Pending('Recovery context changed',status='needs_input_reconciliation')
    while True:
        store.check_stop()
        try:
            return invoke(store)
        except Pending as exc:
            if exc.status not in WAITS or not before_video(store):
                raise
            saved = read(store.run/'state.json',required=True)
            if (saved.get('selected') or saved.get('candidates') or
                saved.get('status') in ('stopped','finished','completed') or
                sha(store.run/'source.txt') != config.get('source_text_sha256') or
                read(store.run/'config.json',required=True) != config):
                raise
            step = key([exc.status, str(exc), saved.get('plan_revision'),
                        len(saved.get('accounted_operations',[])),len(saved.get('usage',{}))])
            counts = ledger['attempts']
            attempt = counts.get(step,0)
            if attempt >= len(DELAYS) or sum(counts.values()) >= TOTAL:
                store.event('preparation_recovery_exhausted', reason=exc.status, step=step)
                raise
            wait = DELAYS[attempt]
            counts[step] = attempt+1
            ledger.update(last_status=exc.status,step=step,not_before=time.time()+wait)
            write(path,ledger)
            store.event('preparation_recovery_wait', step=step, reason=exc.status,
                        seconds=wait,attempt=attempt+1)
        for _ in range(wait):
            store.check_stop()
            sleep(1)
        store.check_stop()
        if (read(store.run/'state.json',required=True) != saved or
            read(store.run/'config.json',required=True) != config or
            sha(store.run/'source.txt') != config.get('source_text_sha256') or
            not before_video(store)):
            raise Pending('Preparation checkpoint changed during wait',status='needs_input_reconciliation')
        # Reload the last atomic state, including usage and operation receipts.
        # The CLI owns this Store, so preserve its identity and Studio overrides.
        store.data = saved
        store.event('preparation_recovery_resume',step=step)
