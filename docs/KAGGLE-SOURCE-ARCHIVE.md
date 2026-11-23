# Recovered Kaggle experiment source

This is a code-only archive of four bounded candidates and one separate
held-out evaluation. It is not a promoted model or a new training result.
The recovered private kernels remain the byte-exact operational originals.

## Public transformations

- Private kernel metadata, account/dataset identifiers and machine metadata
  are excluded. Images, manifests, labels, weights and outputs are excluded.
- Private manifest and checkpoint pins require local environment values:
  `MUNICIPAL_CANDIDATE_MANIFEST_SHA256`,
  `MUNICIPAL_HOLDOUT_MANIFEST_SHA256`, `MUNICIPAL_CHECKPOINT_SHA256`.
  A training template also requires `MUNICIPAL_DATASET_LABEL` for its audit.
  Missing bindings raise rather than selecting an unverified default.
- Embedded worker strings are extracted into adjacent readable Python files.
  Their expected runtime hashes are updated to the extracted source bytes.
- Long numeric literals use Python digit separators. Values are unchanged.
  Public code hashes are adjacent string segments, not removed checks.
- Private paths and per-image hashes are still possible runtime outputs.
  Run only in the approved private environment. Never commit those outputs.

## Preserved experiment logic

The v16 candidate uses the recovered bounded worker. The v17 candidate
changes preprocessing to full-frame letterboxing. The v18 and v19 workers
change source sampling and matched loss weights together. The separate v19
evaluation loads a hash-verified checkpoint with `weights_only=True`, uses
frozen thresholds and has a time cap. The templates preserve leakage checks,
source counts, step/time bounds and failure behavior from the recovered code.

These are historical source templates, not a hardened general-purpose runner.
They write and remove their configured runtime directories. Do not point
runtime variables at unrelated files or run them against untrusted manifests.
No training, GPU job, dataset upload or evaluation runs during repository tests.
No claim is made here about model quality, consent, label review or a completed
new run. Private bindings must be supplied and independently checked before
any real execution. Independent review and normal CI remain merge gates.
