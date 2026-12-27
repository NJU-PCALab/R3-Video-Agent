#!/usr/bin/env python3
"""Register this skill in an existing Codex setup without copying model files."""
import argparse
import os
from pathlib import Path
import sys


def install(home, remove=False):
    src = Path(__file__).resolve().parent / 'skills' / 'r3-film'
    dest = Path(home).expanduser().resolve() / 'skills' / 'r3-film'
    ours = dest.is_symlink() and dest.resolve() == src
    if remove:
        if not ours:
            raise ValueError('No link belonging to this checkout. Nothing removed.')
        dest.unlink()
        print('Unlinked', dest)
        return
    for required in ['SKILL.md','scripts/film.py','renderer/scripts/h3_diffsynth_worker.py']:
        if not (src / required).is_file():
            raise ValueError('Keep the complete project folder together.')
    if not ours:
        if dest.exists() or dest.is_symlink():
            raise ValueError('A different skill already exists at ' + str(dest) + '. Nothing overwritten.')
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(src, target_is_directory=True)
    print('Linked',dest,'to',src)
    print('In a fresh Codex chat, start a request with $r3-film. Keep this checkout in place.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remove', action='store_true', help='Unlink only this checkout')
    args = parser.parse_args()
    try:
        install(os.getenv('CODEX_HOME') or Path.home()/'.codex', args.remove)
    except (OSError, ValueError) as e:
        sys.exit(str(e))
