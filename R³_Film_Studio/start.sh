#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
state="${FILM_STUDIO_DATA:-$HOME/.r3-film-studio}"
case "$state" in
    /*) ;;
    *) echo "FILM_STUDIO_DATA must be an absolute path" >&2; exit 1 ;;
esac
mkdir -p "$state"
export FILM_STUDIO_DATA="$state"
python3 -B -c 'import os, pathlib, sys
p=pathlib.Path(os.environ["FILM_STUDIO_DATA"])
if p.is_symlink() or p.stat().st_uid != os.getuid() or p.stat().st_mode & 0o077 or p.resolve().is_relative_to(pathlib.Path.cwd().resolve()):
    sys.exit("Use a private directory outside the repository (mode 0700)")'
command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || { echo 'Install ffmpeg and ffprobe first.'; exit 1; }
python3 -B manifest.py
exec python3 -B studio/server.py --base "$PWD" --data "$state" --port "${FILM_STUDIO_PORT:-7860}"
