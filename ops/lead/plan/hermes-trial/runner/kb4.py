"""Build the invented base of trial step 4: kb4.py ROOT (below LOCALAPPDATA/cognia-search-run)."""
import json, shutil, sys
from pathlib import Path
sys.path.insert(0, '{{REPOSITORY}}/ops/lead/tools/bench')
import kb_scale as k
root = k.scoped_root(Path(sys.argv[1]), True); src = Path('{{PACKAGE}}/plan/hermes-trial/step4/base')
root.mkdir()
for n in ('service', 'documents', 'registry'): (root / n).mkdir()
(root / 'documents/.cognia-root').write_bytes(b'trial step 4\n'); (root / 'service.toml').write_text(k.config_text(root), encoding='utf-8'); k.configure(root)
names = sorted(p.name for p in src.glob('*.md'))
for i, n in enumerate(names):
    shutil.copyfile(src / n, root / 'documents' / n)
    k.call('--data-root', root / 'service', 'kb', 'ingest', '--root-id', 'documents', '--relative-path', n, '--idempotency-key', f'k{i}')
(root / 'complete.json').write_text(json.dumps(names), encoding='utf-8')
