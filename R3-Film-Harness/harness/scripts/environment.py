"""Discover existing local renderer settings without reading provider secrets."""
import json, os, shutil
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
PIKA='eef684ba1258f0cdbbbda6128188ad2688417f2eb17ff875375e74a32b6d61b5'

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def settings():
    studio=Path(os.environ.get('FILM_STUDIO_DATA','~/.r3-film-studio')).expanduser()
    own=Path('~/.config/r3-film/local.json').expanduser()
    path=Path(os.environ['R3_RUNTIME']).expanduser() if os.getenv('R3_RUNTIME') else next(
        (p for p in [own,studio/'runtime.json',studio/'local.json'] if p.is_file()),own)
    if not path.is_file(): raise FileNotFoundError('Planning is ready. For rendering set R3_RUNTIME or configure local Film Studio.')
    doc=read(path)
    if 'h3_config' in doc:
        doc=dict(image=doc['image_provider'],video=read(Path(doc['h3_config'])),
                 locks=doc['gpu_lock_dir'],media_bin=doc.get('media_bin'),speech=doc.get('speech_verification'))
    cfg=dict(workers=doc.get('workers',str(HERE/'renderer')),locks=doc.get('locks',str(path.parent/'locks')),
             media_bin=doc.get('media_bin'),timeout=doc.get('timeout',2400))
    cfg['image']={k:doc['image'][k] for k in ('python','model_path')}
    v=doc['video']
    cfg['video']={k:v[k] for k in ('diffsynth_python','diffsynth_project','ref2va_weights','pika_ref2va_lora_path',
                 'pika_ref2va_lora_sha256','export_width','export_height','attention_backend','ref_image_short_edge') if k in v}
    cfg['video'].setdefault('pika_ref2va_lora_sha256',PIKA)
    a=doc.get('speech')
    if a and a.get('asr_python') and a.get('asr_model_path'):
        cfg['speech']={k:a[k] for k in ('asr_python','asr_model_path','language') if k in a}
        cfg['speech']['worker']=a.get('worker',str(HERE/'renderer/speech_worker.py'))
    return cfg

def _check_paths(cfg):
    """Check the layout consumed by the two workers without importing GPU code."""
    missing = []
    for section, name, kind in (
        ('image', 'python', 'executable'),
        ('image', 'model_path', 'directory'),
        ('video', 'diffsynth_python', 'executable'),
        ('video', 'diffsynth_project', 'directory'),
        ('video', 'ref2va_weights', 'directory'),
        ('video', 'pika_ref2va_lora_path', 'file'),
    ):
        value = cfg[section].get(name)
        p = Path(value) if isinstance(value, str) else Path()
        valid = p.is_absolute() and (p.is_dir() if kind == 'directory' else p.is_file())
        if not valid or (kind == 'executable' and not os.access(p, os.X_OK)):
            missing.append(section + '.' + name)
            continue
        if name == 'model_path':
            index = p / 'model_index.json'
            if not index.is_file() or read(index).get('_class_name') != 'QwenImage21Pipeline':
                missing.append('image.model_path/model_index.json (QwenImage21Pipeline)')
        if name == 'ref2va_weights':
            transformer = (p / 'transformer').resolve()
            if transformer.name != 'transformer' or transformer.parent.name.lower() != 'ref2va':
                missing.append('Ref2VA/transformer')
            for part in ('transformer/model-*.safetensors', 'text_encoder/model-*.safetensors',
                         'video_vae/source/model.safetensors', 'audio_vae/model.safetensors'):
                if not any(f.is_file() for f in p.glob(part)):
                    missing.append('Ref2VA/' + part)
            if not (p / 'processor').is_dir():
                missing.append('Ref2VA/processor')
    for worker in ('avh_model_worker', 'h3_diffsynth_worker', 'h3_pika', 'h3_pdd', 'h3_acceleration'):
        if not (Path(cfg['workers']) / 'scripts' / (worker + '.py')).is_file():
            missing.append(worker)
    for exe in ('ffmpeg', 'ffprobe', 'nvidia-smi'):
        if not (shutil.which(exe) or (cfg['media_bin'] and shutil.which(exe, path=cfg['media_bin']))):
            missing.append(exe)
    return missing


def doctor():
    print('Preproduction: available (Python standard library)')
    try:
        cfg = settings()
        missing = _check_paths(cfg)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError):
        print('Check the renderer configuration and model metadata. '
              'Set R3_RUNTIME or use ~/.config/r3-film/local.json. '
              'See assets/runtime.example.json for the required fields.')
        return False
    print('Blind ASR:', 'configured' if 'speech' in cfg else 'optional, not configured')
    print('Render paths:', 'missing ' + ', '.join(missing) if missing else 'present; models not loaded')
    return not missing
