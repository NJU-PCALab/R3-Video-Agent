#!/usr/bin/env python3
"""Register R³ Film Harness in an existing Codex setup without copying model files."""
import argparse
import hashlib
import os
from pathlib import Path
import sys
import tempfile


ENTRY = 'SKILL.md'
STAMP = '.r3-entry.sha256'
DIRECTORIES = ('agents', 'assets', 'references', 'renderer', 'scripts')


def managed(dest, src):
    """Recognize both the old file link and an unedited local copy."""
    if dest.is_symlink():
        return dest.resolve() == src.parent / 'skills' / 'r3-film'
    if not dest.is_dir():
        return False
    names = {p.name for p in dest.iterdir()}
    if not all((dest / n).is_symlink() and (dest / n).readlink() == src / n
               for n in DIRECTORIES):
        return False
    entry, stamp = dest / ENTRY, dest / STAMP
    expected = set(DIRECTORIES) | {ENTRY}
    if entry.is_symlink():
        return names == expected and entry.readlink() == src / 'HARNESS.md'
    return (names == expected | {STAMP} and entry.is_file()
            and not stamp.is_symlink() and stamp.is_file()
            and stamp.read_bytes() == hashlib.sha256(entry.read_bytes()).hexdigest().encode())


def install(home, remove=False):
    src = Path(__file__).resolve().parent / 'harness'
    dest = Path(home).expanduser().resolve() / 'skills' / 'r3-film'
    exists = dest.exists() or dest.is_symlink()
    if exists and not managed(dest, src):
        raise ValueError(f'Foreign or modified installation at {dest}. Nothing changed.')
    if remove:
        if not exists:
            raise ValueError('No installation from this checkout. Nothing removed.')
        if not dest.is_symlink():
            for name in (*DIRECTORIES, ENTRY, STAMP):
                (dest / name).unlink(missing_ok=True)
            dest.rmdir()
        else:
            dest.unlink()
        print('Removed', dest)
        return

    required = ('HARNESS.md', 'scripts/film.py', 'renderer/scripts/h3_diffsynth_worker.py')
    if not all((src / n).is_dir() for n in DIRECTORIES) or not all(
            (src / n).is_file() for n in required):
        raise ValueError('Keep the complete project folder together.')
    content = (src / 'HARNESS.md').read_bytes()
    if (exists and not dest.is_symlink() and not (dest / ENTRY).is_symlink()
            and (dest / ENTRY).read_bytes() == content):
        print('Already installed at', dest)
        return

    # Codex discovery needs a regular entry file. Keep the five directories live.
    # Stage the complete registration before replacing a previous installation.
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.r3-install-') as tmp:
        stage, previous = Path(tmp) / 'new', Path(tmp) / 'previous'
        stage.mkdir()
        for name in DIRECTORIES:
            (stage / name).symlink_to(src / name, target_is_directory=True)
        (stage / ENTRY).write_bytes(content)
        (stage / STAMP).write_bytes(hashlib.sha256(content).hexdigest().encode())
        if exists:
            dest.rename(previous)
        try:
            stage.rename(dest)
        except OSError:
            if exists:
                previous.rename(dest)
            raise
    print('Installed', dest, 'from', src)
    print('In a fresh Codex chat, start a request with $r3-film. Keep this checkout in place.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remove', action='store_true', help='Remove only this checkout’s registration')
    args = parser.parse_args()
    try:
        install(os.getenv('CODEX_HOME') or Path.home()/'.codex', args.remove)
    except (OSError, ValueError) as e:
        sys.exit(str(e))
