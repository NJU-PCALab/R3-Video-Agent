"""Publish a complete versioned set of browser modules before switching the entry page."""
import hashlib
import json
from pathlib import Path
import re
import tempfile


NAME=re.compile(r'[a-z][a-z0-9.-]*\.(?:html|js|css|woff2|ico)')


class BrowserBuild:
    def __init__(self,source,data):
        self.root=Path(data)/'web-builds'
        self.root.mkdir(parents=True,exist_ok=True)
        source=Path(source)
        files=sorted(p for p in source.iterdir() if p.is_file() and not p.is_symlink() and NAME.fullmatch(p.name))
        payload={p.name:p.read_bytes() for p in files}
        manifest={name:hashlib.sha256(data).hexdigest() for name,data in payload.items()}
        if not {'index.html','app.js','ui.css'}<=manifest.keys():
            raise ValueError('Incomplete browser build')
        # Relative module imports, scripts, and styles must all exist before serving index.
        for name,raw in payload.items():
            if name.endswith('.js'):
                deps=re.findall(r"""(?:from\s*|import\s*)['"]\./([\w.-]+)['"]""",raw.decode('utf-8'))
            elif name=='index.html':
                deps=re.findall(r'''(?:href|src)="([\w.-]+\.(?:css|js))"''',raw.decode('utf-8'))
            else:
                continue
            if any(dep not in manifest for dep in deps):
                raise ValueError('Unresolved browser module in '+name)
        digest=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()[:20]
        target=self.root/digest
        if not target.is_dir():
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                staged=Path(tmp)/'build'
                staged.mkdir()
                for name,raw in payload.items():
                    (staged/name).write_bytes(raw)
                (staged/'manifest.json').write_text(json.dumps(manifest,sort_keys=True))
                try:
                    staged.rename(target)
                except OSError:
                    if not target.is_dir():
                        raise
        self.id=digest
        self.index=re.sub(rb'((?:href|src)=")([\w.-]+\.(?:css|js))"',lambda m:m[1]+b'assets/'+digest.encode()+b'/'+m[2]+b'"',payload['index.html'])

    def file(self,build,name):
        if not re.fullmatch('[a-f0-9]{20}',build) or not NAME.fullmatch(name) or name=='index.html':
            return None
        path=self.root/build/name
        return path if path.is_file() and not path.is_symlink() else None
