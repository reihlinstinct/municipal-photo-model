"""Score source-balanced candidate v19 (87.5/12.5) on the frozen 94-row test-v2. Eval-only."""
from pathlib import Path
import glob
import hashlib
import json
import os

import torch
from PIL import Image
from sklearn.metrics import precision_recall_fscore_support
from torchvision import models

LABELS = ['sidewalk_parking', 'red_white', 'crosswalk_obstruction']
EXPECTED_CODE = {
    'train_bounded.py': ('59addb' 'caf735' 'a52983' 'c73793' '4bda38' '2dc992' 'cb66d1' '5a688a' 'b3835c' '0f0636' 'a879'),
    'training_worker.py': ('ada967' '493b8c' 'd79f1a' '706a19' 'e30b43' 'd3d1b1' 'cdf4cc' 'be65b4' '4cd682' '27a14d' 'a317'),
}

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def one(pattern):
    hits = glob.glob(pattern, recursive=True)
    if len(hits) != 1:
        raise RuntimeError(f'expected one match for {pattern}, got {hits}')
    return hits[0]

import signal
signal.signal(signal.SIGALRM,lambda *_: (_ for _ in ()).throw(TimeoutError('600 second eval cap')))
signal.alarm(600)
ckpt_path = one('/kaggle/input/**/bounded-checkpoint.pt')
EXPECTED_CHECKPOINT=os.environ['MUNICIPAL_CHECKPOINT_SHA256']
if EXPECTED_CHECKPOINT is None or sha256(ckpt_path)!=EXPECTED_CHECKPOINT:
    raise ValueError('Verified checkpoint SHA required')
metrics_path = one('/kaggle/input/**/bounded-metrics.json')
manifest_path = one('/kaggle/input/**/manifest.test-v2.json')
code_hits = {name: one(f'/kaggle/input/**/{name}') for name in EXPECTED_CODE}
code_hashes = {name: sha256(path) for name, path in code_hits.items()}
if code_hashes != EXPECTED_CODE:
    raise RuntimeError(f'code hash mismatch: {code_hashes}')
if sha256(manifest_path) != os.environ['MUNICIPAL_HOLDOUT_MANIFEST_SHA256']:
    raise ValueError('Frozen94 manifest changed')
rows = json.loads(Path(manifest_path).read_text())
if len(rows) != 94:
    raise ValueError('Frozen94 row count changed')
train_metrics = json.loads(Path(metrics_path).read_text())
thresholds = {label: float(train_metrics[label]['threshold']) for label in LABELS}
image_files = [p for p in glob.glob('/kaggle/input/**/*', recursive=True) if Path(p).suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}]
by_name = {}
for p in image_files:
    by_name.setdefault(Path(p).name, []).append(p)
resolved = []
for row in rows:
    candidates = by_name.get(Path(row['image']).name, [])
    matches = [p for p in candidates if sha256(p) == row['image_sha256']]
    if len(matches) != 1:
        raise RuntimeError('test-v2 image SHA resolution failed for ' + row['image'])
    resolved.append(matches[0])

device = 'cuda' if torch.cuda.is_available() else 'cpu'
model = models.resnet18(weights=None)
model.fc = torch.nn.Linear(model.fc.in_features, len(LABELS))
state = torch.load(ckpt_path, map_location='cpu', weights_only=True)
model.load_state_dict(state)
model.to(device).eval()
tf = models.ResNet18_Weights.DEFAULT.transforms()
probs = []
with torch.no_grad():
    for path in resolved:
        with Image.open(path) as im:
            x = tf(im.convert('RGB')).unsqueeze(0).to(device)
        probs.append(model(x).sigmoid().cpu()[0].tolist())

def scope_metrics(scope):
    if scope == 'all94':
        idx = list(range(len(rows)))
    elif scope == 'frozen53':
        idx = [i for i, r in enumerate(rows) if r.get('origin') == 'frozen53']
    elif scope == 'expansion41':
        idx = [i for i, r in enumerate(rows) if r.get('origin') == 'expansion']
    else:
        raise ValueError(scope)
    out = {}
    for li, label in enumerate(LABELS):
        known = [i for i in idx if rows[i]['label_state'][label] != 'unknown']
        y = [rows[i]['label_state'][label] == 'present' for i in known]
        p = [probs[i][li] >= thresholds[label] for i in known]
        if not y or not any(y) or any(y) == all(y):
            out[label] = None
            continue
        pr, rc, f1, _ = precision_recall_fscore_support(y, p, average='binary', zero_division=0)
        out[label] = {
            'precision': float(pr), 'recall': float(rc), 'f1': float(f1),
            'support': len(y), 'positives': sum(y), 'threshold': thresholds[label],
        }
    return out

result = {
    'purpose': 'source-balanced candidate v19 checkpoint scored on frozen test-v2; eval-only',
    'checkpoint_sha256': sha256(ckpt_path),
    'training_metrics_sha256': sha256(metrics_path),
    'manifest_sha256': sha256(manifest_path),
    'code_hashes': code_hashes,
    'rows': len(rows),
    'predictions': [{'image_sha256': r['image_sha256'], 'probabilities': p} for r,p in zip(rows,probs)],
    'resolved_image_sha_rows': len(resolved),
    'thresholds': thresholds,
    'scopes': {scope: scope_metrics(scope) for scope in ('all94', 'frozen53', 'expansion41')},
    'expected_frozen53_from_training_output': {label: train_metrics[label]['all'] for label in LABELS},
}
Path('/kaggle/working/source-balanced-v19-testv2-eval.json').write_text(json.dumps(result, indent=2))
print('EVAL ' + json.dumps(result, sort_keys=True), flush=True)
print('DONE', flush=True)
