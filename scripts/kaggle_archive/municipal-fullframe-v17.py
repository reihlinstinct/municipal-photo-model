# %% [code]
"""Mined-negative municipal candidate. Private bounded training, no promotion."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import Counter


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def input_roots() -> list[Path]:
    override = os.environ.get('MUNICIPAL_INPUT_ROOTS')
    if override:
        return [Path(p) for p in override.split(os.pathsep) if p]
    return [Path('/kaggle/input')]


roots = input_roots()
files = []
for base in roots:
    files.extend(p for p in base.rglob('*') if p.is_file())
manifest_path = next(p for p in files if p.name == 'manifest.mined-negative-candidate.json')
bundle = manifest_path.parent
code = next(p.parent for p in bundle.rglob('train_bounded.py'))
audit_path = bundle / 'candidate-audit.json'
expected = {'train_bounded.py': ('59addb' 'caf735' 'a52983' 'c73793' '4bda38' '2dc992' 'cb66d1' '5a688a' 'b3835c' '0f0636' 'a879'), 'training_worker.py': ('64a17d' '7208fd' 'e6907e' '956add' '16bead' '3d2587' '3184fb' 'ef91db' '4825a3' '0463e7' '212c')}
for name, digest in expected.items():
    if sha256(code / name) != digest:
        raise ValueError('Candidate training code hash mismatch')

# Retain original input validation, then use the predeclared full-frame worker.
original_code = code
def safe_dir(name, default):
    raw = os.environ.get(name, '').strip() or default
    path = Path(raw)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError(name + ' must be an absolute path without ..')
    path = path.resolve()
    bases = [Path('/kaggle/working').resolve(), Path('/tmp').resolve()]
    if not any(base in path.parents for base in bases):
        raise ValueError(name + ' must be a strict subdirectory of /kaggle/working or /tmp')
    protected = [Path.home().resolve(), Path(__file__).resolve().parent] + [p.resolve() for p in input_roots()]
    for item in protected:
        if path == item or item in path.parents or path in item.parents:
            raise ValueError(name + ' overlaps a protected directory')
    return path


MARKER = '.municipal-train-root'


def clear_root(root):
    if root.exists():
        if not root.is_dir() or root.is_symlink():
            raise ValueError('train root is not a plain directory')
        if any(root.iterdir()) and not (root / MARKER).exists():
            raise ValueError('refusing to delete a non-empty directory without the marker')
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / MARKER).write_text('created by the archived launcher\n')

code = safe_dir('MUNICIPAL_RUNTIME_CODE', '/kaggle/working/runtime-code')
code.mkdir(parents=True, exist_ok=True)
shutil.copyfile(original_code / 'train_bounded.py', code / 'train_bounded.py')
(code / 'training_worker.py').write_text(Path(__file__).with_name('municipal-fullframe-v17-worker.py').read_text())
expected_runtime = {'train_bounded.py': ('59addb' 'caf735' 'a52983' 'c73793' '4bda38' '2dc992' 'cb66d1' '5a688a' 'b3835c' '0f0636' 'a879'), 'training_worker.py': ('e9df0c' '0c79f5' '3dcd8a' '9835f5' '2b588c' 'b80112' '1b6f22' '2587e1' '6cde56' '376cb1' '3ce1')}
for name, digest in expected_runtime.items():
    if sha256(code / name) != digest:
        raise ValueError('Full-frame runtime hash mismatch')
(code.parent / 'fullframe-experiment.json').write_text(json.dumps({
    'name': 'v17 full-frame image-label consistency',
    'comparator': 'v15 clean control; v16 same-data prior preprocessing reference',
    'change': 'preserve complete frame with aspect-ratio-preserving letterbox; remove random crop and rotation; matching eval transform',
    'manifest_sha256': sha256(manifest_path),
    'code_sha256': expected_runtime,
    'limits': {'steps':100, 'total_seconds':2700, 'no_progress_seconds':120},
    'no_promotion_or_deployment': True,
}, indent=2))

if sha256(manifest_path) != os.environ['MUNICIPAL_CANDIDATE_MANIFEST_SHA256']:
    raise ValueError('Candidate manifest hash mismatch')
rows = json.loads(manifest_path.read_text())
holdout_name = 'frozen-test-v2-manifest.json'
holdout_path = next((p for p in files if p.name == holdout_name), None)
if holdout_path is not None:
    holdout_hashes = {r['image_sha256'] for r in json.loads(holdout_path.read_text())}
else:
    raise ValueError('Frozen holdout manifest is required')

if len(rows) != 1564:
    raise ValueError(f'clean control row count changed: {len(rows)}')
if Counter(r['split'] for r in rows) != {'train': 1460, 'val': 51, 'test': 53}:
    raise ValueError(f'clean control split counts changed: {Counter(r["split"] for r in rows)}')
by_sha = {}
by_group = {}
for row in rows:
    by_sha.setdefault(row['image_sha256'], set()).add(row['split'])
    by_group.setdefault(row['group_id'], set()).add(row['split'])
if any(len(splits) > 1 for splits in by_sha.values()):
    raise ValueError('clean control SHA cross-split leakage')
if any(len(splits) > 1 for splits in by_group.values()):
    raise ValueError('clean control group cross-split leakage')
if holdout_hashes and any(row['split'] in {'train', 'val'} and row['image_sha256'] in holdout_hashes for row in rows):
    raise ValueError('clean control still overlaps frozen test-v2')

by_name = {}
for path in files:
    if path.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}:
        by_name.setdefault(path.name, []).append(path)

root = safe_dir('MUNICIPAL_TRAIN_ROOT', '/kaggle/working/train-root')
clear_root(root)
(root / 'images').mkdir(parents=True, exist_ok=True)
for row in rows:
    candidates = by_name.get(Path(row['image']).name, [])
    match = next((p for p in candidates if sha256(p) == row['image_sha256']), None)
    if match is None:
        raise ValueError('Missing SHA-matched image for clean control row')
    target = root / row['image']
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('Unsafe image path')
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(match, target)
(root / 'manifest.reviewed.json').write_text(json.dumps(rows, separators=(',', ':')))
(root / 'manifest.v5.json').write_text(json.dumps(rows, separators=(',', ':')))
shutil.copyfile(audit_path, '/kaggle/working/clean-control-audit-summary.json' if Path('/kaggle/working').exists() else '/tmp/candidate-audit.json')
code_hashes = {p.name: sha256(p) for p in sorted(code.glob('*.py'))}
print('CODE', json.dumps({'dataset': os.environ['MUNICIPAL_DATASET_LABEL'], 'sha256': code_hashes}, sort_keys=True), flush=True)
print('DATA_READY', json.dumps({'rows': len(rows), 'splits': Counter(r['split'] for r in rows)}, sort_keys=True), flush=True)
if os.environ.get('CANDIDATE_PREPARE_ONLY') == '1':
    print('PREPARE_ONLY_DONE', flush=True)
    raise SystemExit(0)
result = subprocess.run(
    [sys.executable, str(code / 'train_bounded.py'), '--root', str(root)],
    capture_output=True,
    text=True,
    timeout=2760,
    cwd='/kaggle/working' if Path('/kaggle/working').exists() else None,
)
if os.environ.get('CANDIDATE_KEEP_TRAIN_ROOT') != '1':
    shutil.rmtree(root, ignore_errors=True)
print('SUPERVISOR_STDOUT', result.stdout.strip(), flush=True)
print('SUPERVISOR_STDERR', result.stderr.strip()[:2000], flush=True)
print('RETURNCODE', result.returncode, flush=True)
if result.returncode:
    raise RuntimeError('clean control shared-backbone run failed')
metrics_path = Path('/kaggle/working/bounded-metrics.json')
if not metrics_path.exists():
    metrics_path = Path('bounded-metrics.json')
if not metrics_path.exists():
    raise RuntimeError('metrics missing after clean control run')
print('METRICS', metrics_path.read_text(), flush=True)
print('DONE', flush=True)
