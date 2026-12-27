#!/usr/bin/env python3
"""Register R³ Film Harness in an existing Codex setup without copying model files."""
import argparse
import os
from pathlib import Path
import sys


def install(home, remove=False):
    checkout = Path(__file__).resolve().parent
    src = checkout / 'harness'
    dest = Path(home).expanduser().resolve() / 'skills' / 'r3-film'
    # Only the local Codex entry uses the host's required filename.
    links = {'SKILL.md': src / 'HARNESS.md'}
    links.update({n: src / n for n in ('agents', 'assets', 'references', 'renderer', 'scripts')})
    legacy = dest.is_symlink() and dest.resolve() == checkout / 'skills' / 'r3-film'
    ours = (not dest.is_symlink() and dest.is_dir()
            and {p.name for p in dest.iterdir()} == set(links)
            and all((dest / n).is_symlink() and (dest / n).readlink() == target
                    for n, target in links.items()))
    if remove:
        if legacy:
            dest.unlink()
        elif ours:
            for name in links:
                (dest / name).unlink()
            dest.rmdir()
        else:
            raise ValueError('No unmodified installation from this checkout. Nothing removed.')
        print('Unlinked', dest)
        return
    if not all(path.exists() for path in links.values()) or not all(
            (src / n).is_file() for n in ('scripts/film.py', 'renderer/scripts/h3_diffsynth_worker.py')):
        raise ValueError('Keep the complete project folder together.')
    if not ours:
        if not legacy and (dest.exists() or dest.is_symlink()):
            raise ValueError('Another installation exists at ' + str(dest) + '. Nothing overwritten.')
        if legacy:
            dest.unlink()
        created = []
        made_dir = False
        try:
            dest.mkdir(parents=True)
            made_dir = True
            for name, target in links.items():
                (dest / name).symlink_to(target, target_is_directory=target.is_dir())
                created.append(dest / name)
        except OSError:
            for link in created:
                link.unlink()
            if made_dir:
                dest.rmdir()
            if legacy:
                dest.symlink_to(checkout / 'skills' / 'r3-film', target_is_directory=True)
            raise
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
