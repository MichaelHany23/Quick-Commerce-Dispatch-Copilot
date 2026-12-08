# Data Directory

`raw/` and `processed/` are local/generated data areas and are git-ignored. Do not commit Cairo extracts, matrices, model files, customer data, or large simulator output.

Use the scripts under `scripts/` only after P00 confirms source and license terms. Store small, non-secret provenance manifests in `manifests/`; each must record source, license/attribution, retrieval date, version/checksum, transform command, CRS/timezone, and intended use. Raw extracts and generated assets remain ignored. CI must use tiny checked-in synthetic fixtures, never download the full geography.

`benchmarks/solomon/` contains only licensed small benchmark fixtures or acquisition instructions. `benchmarks/golden/` is the fixed deterministic synthetic evaluation set; changing it requires a reviewed rationale and regenerated report.
