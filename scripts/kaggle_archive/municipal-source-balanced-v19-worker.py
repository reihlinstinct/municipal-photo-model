"""Internal worker: only launched by train_bounded.py, never an upload tool."""
from __future__ import annotations
import argparse
import contextlib
import json
import os
import sys
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or newer is required")

LABELS = ['sidewalk_parking', 'red_white', 'crosswalk_obstruction']

def validate_review_row(row):
    status = row.get('review_status')
    if status not in {'approved_visual_event_and_target', 'approved_image_level_human', 'approved_image_level_ai_negative'}:
        raise ValueError('Review images/events/target boxes first')
    if row.get('split') not in {'train', 'val', 'test'}:
        raise ValueError('Invalid split')
    if status == 'approved_visual_event_and_target' and row.get('target_vehicle_box') is None:
        raise ValueError('Target box required')
    labels = row.get('label_state', {})
    if set(labels) != set(LABELS) or not all(labels[k] in {'present', 'absent', 'unknown'} for k in LABELS):
        raise ValueError('Invalid label states')
    if status == 'approved_image_level_ai_negative':
        if row['split'] != 'train' or any(labels[k] != 'absent' for k in LABELS):
            raise ValueError('AI negatives are train-only and all targets must be absent')
        if row.get('reviewer') != 'Instinct AI visual reviewer, not human review':
            raise ValueError('Explicit AI review provenance required')
        if row.get('target_vehicle_box') is not None:
            raise ValueError('Image-level AI negatives must not claim a vehicle target box')

def run(args, emit):
    import torch
    if not torch.cuda.is_available():
        raise ValueError('CUDA required')
    emit(heartbeat='setup', progress=1)
    setup_progress = 1
    from pathlib import Path
    import json, hashlib, random
    ROOT = Path(args.root)
    manifest = json.loads((ROOT / 'manifest.v5.json').read_text())
    LABELS = ['sidewalk_parking', 'red_white', 'crosswalk_obstruction']
    if not (manifest):
        raise ValueError('No reviewed manifest')
    for row in manifest:
        validate_review_row(row)
        setup_progress += 1
        emit(heartbeat='setup', progress=setup_progress)
        path = ROOT / row['image']
        if not (hashlib.sha256(path.read_bytes()).hexdigest() == row['image_sha256']):
            raise ValueError('Review or data validation failed: sha mismatch ' + row['image'])
    # Whole-location/event groups never cross partitions.
    seen={}
    for row in manifest:
        if not (seen.setdefault(row['group_id'], row['split']) == row['split']):
            raise ValueError('Group leakage')
    if not ({r['split'] for r in manifest} == {'train','val','test'}):
        raise ValueError('Review or data validation failed')

    import torch
    from torch import nn
    from torch.utils.data import Dataset, DataLoader, WeightedRandomSampler
    from torchvision import models, transforms
    from PIL import Image
    random.seed(329); torch.manual_seed(329)
    device = 'cuda'
    eval_tf = models.ResNet18_Weights.DEFAULT.transforms()
    train_tf = transforms.Compose([
        transforms.RandomResizedCrop(224, scale=(0.6, 1.0)),
        transforms.RandomHorizontalFlip(),
        transforms.ColorJitter(0.2, 0.2, 0.2, 0.05),
        transforms.RandomRotation(7),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])
    class Photos(Dataset):
        def __init__(self, split): self.rows=[r for r in manifest if r['split']==split]; self.tf = train_tf if split=='train' else eval_tf
        def __len__(self): return len(self.rows)
        def __getitem__(self,i):
            r=self.rows[i]
            with Image.open(ROOT/r['image']) as image: x=self.tf(image.convert('RGB'))
            y=torch.tensor([r['label_state'][k]=='present' for k in LABELS],dtype=torch.float32)
            known=torch.tensor([r['label_state'][k]!='unknown' for k in LABELS],dtype=torch.float32)
            return x,y,known
    train=Photos('train'); val=Photos('val'); test=Photos('test')
    if not (min(len(train),len(val),len(test))>0):
        raise ValueError('Review or data validation failed')
    # Weight download occurs only during separately approved notebook execution.
    setup_progress += 1
    emit(heartbeat='setup', progress=setup_progress)
    model=models.resnet18(weights=models.ResNet18_Weights.DEFAULT)
    for p in model.parameters(): p.requires_grad=False
    model.fc=nn.Linear(model.fc.in_features,len(LABELS))
    for p in model.layer4.parameters(): p.requires_grad=True
    model.to(device)
    y=torch.stack([train[i][1] for i in range(len(train))])
    known=torch.stack([train[i][2] for i in range(len(train))])
    original=[row['review_status']!='approved_image_level_ai_negative' for row in train.rows]
    if sum(original)!=748 or len(original)-sum(original)!=712:
        raise ValueError('Source pool changed')
    draw_weights=torch.tensor([.875/748 if flag else .125/712 for flag in original],dtype=torch.float64)
    probabilities=draw_weights/draw_weights.sum()
    pos=((y*known).double()*probabilities[:,None]).sum(0)
    n_known=(known.double()*probabilities[:,None]).sum(0)
    expected_weights=torch.tensor([1.051_767_048_282_728,2.029_731_689_630_166_7,5.639_508_928_571_428],dtype=torch.float64)
    if not torch.allclose((n_known-pos)/pos,expected_weights,rtol=1e-9,atol=1e-9):
        raise ValueError('Effective class weights changed')
    Path('source-balance-audit.json').write_text(json.dumps({
        'original_rows':sum(original),'mined_rows':len(original)-sum(original),
        'source_draw_probability':{'original':.875,'mined':.125},
        'effective_positive_weight':((n_known-pos)/pos).tolist(),
        'replacement':True,'samples_per_epoch':len(train),
        'coupled_intervention':'source sampling and matched effective loss weights',
        'no_new_images_or_deployment':True,
    },indent=2))
    if not (torch.all(pos>0) and torch.all(pos<n_known)):
        raise ValueError('Need positive and negative examples per class')
    loss_elem=nn.BCEWithLogitsLoss(pos_weight=((n_known-pos)/pos).float().to(device), reduction='none')
    optimizer=torch.optim.Adam([{'params': model.fc.parameters(), 'lr': 1e-3}, {'params': model.layer4.parameters(), 'lr': 1e-4}])
    sampler=WeightedRandomSampler(draw_weights,num_samples=len(train),replacement=True,generator=torch.Generator().manual_seed(329))
    train_loader=DataLoader(train,batch_size=32,sampler=sampler,num_workers=0)
    emit(stage="train")
    steps = 0
    for epoch in range(12):
        model.train()
        for module in model.modules():
            if isinstance(module, nn.BatchNorm2d): module.eval()
        for x,y,known in train_loader:
            if steps >= 100: break
            optimizer.zero_grad()
            per=loss_elem(model(x.to(device)),y.to(device))*known.to(device)
            loss=per.sum()/known.sum().clamp(min=1)
            if not (torch.isfinite(loss)):
                raise ValueError('Nonfinite loss')
            loss.backward();optimizer.step()
            steps += 1
            emit(step=steps, loss=float(loss.detach().cpu()))
        torch.save(model.state_dict(), 'bounded-checkpoint.pt')
        if steps >= 100: break
    emit(stage="evaluate")

    from sklearn.metrics import precision_recall_fscore_support
    import numpy as np
    evaluation_progress = 0
    @torch.no_grad()
    def predict(ds):
        nonlocal evaluation_progress
        model.eval();probs=[];truth=[];knowns=[];subs=[]
        for x,y,known in DataLoader(ds,batch_size=16,num_workers=0):
            evaluation_progress += 1
            emit(heartbeat='evaluate', progress=evaluation_progress)
            probs.append(model(x.to(device)).sigmoid().cpu().numpy());truth.append(y.numpy());knowns.append(known.numpy())
            subs.extend(r['subset'] for r in ds.rows[len(subs):len(subs)+len(y)])
        return np.concatenate(probs),np.concatenate(truth),np.concatenate(knowns),subs
    vp,vy,vk,_=predict(val)
    thresholds=[]
    for i in range(len(LABELS)):
        m=vk[:,i]>0
        scores=[]
        for threshold in np.arange(.1,.91,.05):
            _,_,f,_=precision_recall_fscore_support(vy[m,i],vp[m,i]>=threshold,average='binary',zero_division=0)
            scores.append((f,threshold))
        thresholds.append(max(scores)[1])
    tp,ty,tk,tsubs=predict(test)
    metrics = {}
    for i,label in enumerate(LABELS):
        entry={}
        for scope,mask in (('all',tk[:,i]>0),
                           ('pool441',(tk[:,i]>0)&(np.array(tsubs)=='pool441')),
                           ('xwalk159',(tk[:,i]>0)&(np.array(tsubs)=='xwalk159'))):
            if mask.sum()==0 or ty[mask,i].sum()==0 or (1-ty[mask,i]).sum()==0:
                entry[scope]=None
                continue
            p,r,f,s=precision_recall_fscore_support(ty[mask,i],tp[mask,i]>=thresholds[i],average='binary',zero_division=0)
            entry[scope]=dict(precision=float(p),recall=float(r),f1=float(f),support=int(ty[mask,i].sum()+ (1-ty[mask,i]).sum()))
        entry['threshold']=float(thresholds[i])
        metrics[label]=entry
    # Report group counts and exclusions, not only image counts. No legal-violation accuracy claim.

    Path('bounded-metrics.json').write_text(json.dumps(metrics))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    args = parser.parse_args()
    protocol = sys.stdout
    def emit(**event):
        print(json.dumps(event, allow_nan=False), file=protocol, flush=True)
    try:
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            run(args, emit)
    except Exception:
        return 1
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
