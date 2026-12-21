"""Verify actual local audio workers and retain acoustic/hash evidence for preflight."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lite.media import Media
from lite.storage import Store, lock, read, sha, write


PROBES = {
    'voice_design': {
        'kind': 'audio', 'role': 'voice', 'generator': 'voice_design',
        'language': 'Chinese', 'speaker': 'Runtime probe speaker',
        'prompt': 'A fictional adult with a calm, clear speaking voice. No background noise or music.',
    },
    'voice_clone': {
        'kind': 'audio', 'role': 'voice', 'generator': 'voice_clone',
        'language': 'Chinese', 'speaker': 'Runtime probe speaker',
    },
    'music': {
        'kind': 'audio', 'role': 'music', 'generator': 'music',
        'prompt': 'A brief instrumental piano phrase with no speech or singing.',
        'seconds': 8,
    },
}


def probe_config(config):
    from lite import task_parameters
    device = config['audio_provider']['device']
    probe = dict(config, lite_root=str(Path(__file__).resolve().parents[1]),
                 task_contract=dict(config['task_contract'], benchmark_id='audio_check',
                                    story_index=0, physical_gpu=device, language='Chinese'),
                 audio_provider=dict(config['audio_provider'], voice_design_backend='local_tts'))
    if not task_parameters.admission(probe, device):
        raise ValueError('Audio check requires the GPU selected during configuration.')
    return probe


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    config = probe_config(read(parser.parse_args().config, required=True))
    output = Path(config['audio_provider']['readiness']).parent
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock(output / 'probe.lock', nonblocking=True):
        run = output / 'run'
        # A replay keeps the original worker requests and receipts. Only a
        # hash of the private config accompanies the probe artifacts.
        config_digest = sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        digest_path = run / 'probe_config_sha256.json'
        original_digest = read(digest_path)
        if original_digest is not None and original_digest != config_digest:
            parser.error('The probe workspace belongs to a different configuration')
        if original_digest is None:
            write(digest_path, config_digest)
        media = Media(Store(run), config)
        evidence = {}
        original_voice = None
        for mode, spec in PROBES.items():
            reference = original_voice if mode == 'voice_clone' else None
            receipt = media.audio('probe_' + mode, spec, reference, seed=6701)
            waveform = Path(receipt['path'])
            original = Path(receipt['full_path'])
            worker = Path(receipt['provenance']['worker_response'])
            measured = media.audio_info(waveform)
            if (read(worker, required=True).get('ok') is not True
                    or sha(waveform) != receipt['sha256']
                    or sha(original) != receipt['full_sha256']
                    or measured['seconds'] < 2
                    or mode == 'voice_clone'
                    and receipt['provenance'].get('reference_sha256') != original_voice['sha256']):
                raise RuntimeError('Audio probe evidence differs for ' + mode)
            if mode == 'voice_design':
                original_voice = receipt
            evidence[mode] = {'waveform_sha256': sha(waveform), 'original_sha256': sha(original),
                              'worker_receipt_sha256': sha(worker), 'seconds': measured['seconds']}
        write(output / 'readiness.json', {'runtime_ready': True, 'time': time.time(),
                                          'runtime_evidence': evidence, 'provider_calls': 0})
    print(output / 'readiness.json')


if __name__ == '__main__':
    main()
