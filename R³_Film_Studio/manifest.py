"""Seal or check the exact Agent sources copied into a job workspace."""
from pathlib import Path
import argparse
import json
from hashlib import sha256

AGENT = Path(__file__).resolve().parent / 'agent'


def verify(write=False):
    guide = AGENT / 'resources/ref-en.txt'
    if (guide.parent.is_symlink() or guide.is_symlink() or not guide.is_file()
            or sha256(guide.read_bytes()).hexdigest() !=
            '1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7'):
        raise ValueError('Missing or unexpected MiniMax guide. See README.md, Open the studio.')
    files = {}
    for name, pattern in [('lite','*.py'),('tools','*.py'),('resources','*.txt')]:
        for file in sorted((AGENT/name).glob(pattern)):
            if file.is_symlink():
                raise ValueError(f'Invalid link: {file.name}')
            files[file.relative_to(AGENT).as_posix()] = sha256(file.read_bytes()).hexdigest()
    for name in ('execution_capabilities.json','manifest.json'):
        doc = dict(files=files)
        if name.startswith('execution'):
            doc['version'] = 'asset_worker_lifecycle'
        data = (json.dumps(doc, indent=2,sort_keys=True)+'\n').encode()
        if write:
            (AGENT/name).write_bytes(data)
        elif (AGENT/name).read_bytes() != data:
            raise ValueError(f'Check agent/{name} against your source changes')
        files[name] = sha256(data).hexdigest()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='Rebuild after reviewing intentional source edits')
    verify(parser.parse_args().write)
