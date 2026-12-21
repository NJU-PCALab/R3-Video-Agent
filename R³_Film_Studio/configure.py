"""Prepare a private, per-installation runtime. No provider keys, downloads or GPU calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parent


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(path, doc):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        json.dump(doc, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def check(location, kind="dir"):
    path = Path(location)
    if not path.is_absolute() or not (path.is_dir() if kind == "dir" else path.is_file()):
        raise ValueError(f"Expected absolute {kind} path: {path}")
    if kind == "executable" and not os.access(path, os.X_OK):
        raise ValueError(f"Not executable: {path}")
    return path


def validate(settings):
    from workers.lib.h3_av.config import Config
    image, audio, speech, video = (settings[k] for k in ('image', 'audio', 'speech', 'video'))
    for executable in (image['python'], audio['python'], speech['asr_python'], video['diffsynth_python']):
        check(executable, 'executable')
    check(check(speech['asr_model_path']) / 'model.safetensors', 'file')
    index = check(check(image['model_path']) / 'model_index.json', 'file')
    if load(index).get('_class_name') != 'QwenImage21Pipeline':
        raise ValueError('Image weights require QwenImage21Pipeline')
    for k in ('voice_design','voice_clone','music'):
        check(audio['models'][k])
    check(Path(audio['music_source']) / 'acestep/handler.py', 'file')
    for field in ('ref2va_weights', 'fl2va_weights'):
        root = check(video[field])
        for component in ('transformer', 'text_encoder'):
            if not any((root/component).glob('model-*.safetensors')):
                raise ValueError(f'Missing {field} {component} shards')
        check(root/'processor')
        check(root/'video_vae/source/model.safetensors', 'file')
        check(root/'audio_vae/model.safetensors', 'file')
    check(video['diffsynth_project'])
    model = Config.model_validate(video)
    if (model.acceleration_profile != 'balanced' or model.attention_backend != 'flash_attn_3'
            or not model.pika_ref2va_lora_path or not model.fl2va_pdd_lora_path):
        raise ValueError('Use the balanced configuration with all three adapters and FlashAttention')
    expected = load(ROOT / 'config/local.example.json')['video']
    for prefix in ('pika_ref2va_lora','pdd_lora','fl2va_pdd_lora'):
        path = check(video[prefix+'_path'], 'file')
        if digest(path) != expected[prefix+'_sha256'] or video[prefix+'_sha256'] != expected[prefix+'_sha256']:
            raise ValueError(f'Incorrect {prefix} weights')
    return digest(index.with_name('config.json') if index.with_name('config.json').is_file() else index)


def initialize_rates(directory):
    """Publish initial reservation files atomically without resetting a live rate limit."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ('glm', 'gemini', 'doubao'):
        target = directory / (name + '.json')
        with tempfile.NamedTemporaryFile(dir=directory, mode='w') as temp:
            json.dump({'next_allowed_at': 0}, temp)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, target)
            except FileExistsError:
                if target.is_symlink() or not target.is_file():
                    raise ValueError('Expected a private rate reservation file')


def install(settings, state, gpu):
    if gpu not in (0, 1):
        raise ValueError('Select GPU 0 or 1')
    if state.is_symlink() or state.resolve().is_relative_to(ROOT):
        raise ValueError('Choose a private state directory outside the source tree')
    state = state.resolve()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    if state.stat().st_mode & 0o077 or state.stat().st_uid != os.getuid():
        raise ValueError('Use a private state directory owned by this account (0700)')
    config = load(ROOT/'config/production.json')
    media = Path(shutil.which('ffmpeg') or 'ffmpeg').parent
    check(media/'ffmpeg','executable')
    check(media/'ffprobe','executable')
    image_digest = validate(settings)
    backend = ROOT / 'workers'
    locks = state / 'locks'
    locks.mkdir(mode=0o700, exist_ok=True)
    stamp = hashlib.sha256(json.dumps([settings,gpu,image_digest],sort_keys=True).encode()).hexdigest()
    private = state / 'profiles' / stamp
    private.mkdir(parents=True, exist_ok=True, mode=0o700)
    save(private/'video.json', dict(settings['video'],cuda_device=str(gpu)))
    save(private/'authorization.json',dict(fps=24, max_video_candidates_including_first=3,
                                            benchmark_id='audio_check', story_indices=[0],
                                            maximum_post_music_cues=0,physical_gpus=[gpu]))
    config.update(
        media_bin=str(media), production_root=str(backend), gpu_lock_dir=str(locks), rate_limit_root=str(state/'rate'),
        authorization=str(private/'authorization.json'), h3_config=str(private/'video.json'),
        speech_verification=settings['speech'],
        image_provider=dict(settings['image'],device=gpu,revision='local-config-sha256:'+image_digest),
        audio_provider=dict(settings['audio'],device=gpu,
                            lock_file=str(locks/f'gpu_{gpu}.lock'),
                            readiness=str(private/'audio-check/readiness.json')))
    initialize_rates(state/'rate')
    save(state/'runtime.json', config)
    return state/'runtime.json'


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('settings', type=Path)
    args = parser.parse_args()
    state = Path(os.environ.get('FILM_STUDIO_DATA', Path.home()/'.r3-film-studio'))
    try:
        print(install(load(args.settings), state, int(os.environ.get('FILM_STUDIO_GPU', '0'))))
    except (KeyError, ValueError, OSError) as err:
        parser.error(str(err))
