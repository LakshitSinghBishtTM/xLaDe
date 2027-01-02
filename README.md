<p align="center">
  <img alt="xLaDe Logo"
       src="assets/logo/xlade-logo.svg"
       width="260">
</p>

<h1 align="center">xLaDe</h1>
<p align="center">eXperimental Lean 4 advanced Development ecosystem</p>

<p align="center">
  <img src="https://img.shields.io/badge/Model-Hippasus-red" alt="Model">
  <img src="https://img.shields.io/badge/Version-2.3.0-green" alt="Version">
  <img src="https://img.shields.io/badge/Platform-Linux-blue" alt="Platform">
</p>

---

xLaDe is a Linux command-line framework for **non-invasive proof lifecycle assurance, reproducibility, and preservation** around the Lean 4 theorem prover.

Lean 4 and its library ecosystem evolve rapidly, causing proofs compiled under one toolchain to break under newer releases (**proof mortality**) or to compile while theorem statements or transitive axiom footprints silently shift. Rather than modifying Lean 4, maintaining a compiler fork, or altering wrapped repositories, xLaDe operates strictly above Lean 4 as an immutable-project orchestration layer:

1. **Reproducible Environment Snapshots & Isolated Restoration (`run`, `rebuild`, `export`, `import`):** Captures exact `lean-toolchain` identifiers, `lake-manifest.json` dependency graphs, `lakefile` SHA-256 digests, host ABI context, and Git revisions into atomic run records and portable archives.
2. **Semantic Kernel Auditing & Proof Capsules (`audit`, `diff`, `export --capsule`):** Inspects compiled `.olean` modules externally via `lake env lean` and replays proofs through `leanchecker` to verify canonical theorem statement digests and transitive axiom footprints (`propext`, `Classical.choice`, `Quot.sound` vs. `sorryAx`, `Lean.ofReduceBool` / `._native.native_decide.*`, custom axioms, `@[extern]`, and `unsafe`).
3. **Iterated Toolchain Bisection & Zero-Edit Virtual Sysroot Shims (`bisect`):** Locates exact breaking compiler transitions in $O(k \log N)$ steps, classifies diagnostics into an **8-Class Proof Decay Taxonomy**, and tests non-invasive external `-Dweak.*` compatibility overlays without modifying a single file in the target project.
4. **Perturbation Proof Fragility Index (`fragility`):** Combines static tactic-brittleness scanning (with full nested-comment and string-literal lexing) and non-invasive Virtual Sysroot chaos perturbations to score proof mortality risk (`PFI` $\in [0, 1]$) before toolchain upgrades.
5. **Cross-Release Kernel Proof-Term Export & Replay (`replay`, `export --terms`):** Serializes compiled CIC proof-term DAGs in `lean4export` 3.1.0 NDJSON format across Lean 4 releases (`v4.16`–`v4.35+`) and replays raw kernel declarations across newer Lean kernels (`overlay`, `bridged` auto-polyfill, and `foundation` `mkEmptyEnvironment`) and independent external typecheckers (`nanoda` in Rust, `con-ron`, `con-leche`) without invoking the surface elaborator.
6. **Mechanized Lifecycle Specification (`EXP-008`):** Includes a zero-`sorry`, `leanchecker`-verified Lean 4 specification (`experiments/exp-008-formal-spec/XladeSpec.lean`, 13 theorems) formalizing the Elaborator–Kernel Factorisation, non-monotone binary bisection soundness, 3-tier topological DAG replay, and workspace observational non-interference.

---

## Scope and Limitations

- Targets Linux (`POSIX`) environments and requires Python `3.14` or later
- Operates strictly as a CLI orchestration layer above `elan`, `lake`, and `lean` (no GUI/TUI, not a replacement for Lake or a custom theorem prover)
- Never mutates wrapped Lean 4 project source trees

---

## Quick Start

To install the full repository with experiments and formal specifications:

```sh
git clone https://github.com/LakshitSinghBishtTM/xLaDe.git
cd xLaDe
python -m venv venv
source venv/bin/activate
pip install .
xlade
```

To install the standalone CLI package from PyPI:

```sh
pip install xlade
xlade
```

For complete installation instructions, please follow [`docs/install`](docs/install).

---

## Usage

### 1. Direct Standalone Mode (Any Unmodified Lean 4 Repository)

Every assurance command accepts an arbitrary Lean 4 project directory (`.`, `./MyRepo`, `/path/to/repo`) directly without requiring workspace initialization or editing any file in the target project:

```sh
# Audit compiled .olean theorem statements, transitive axioms, and leanchecker replay
xlade audit ./MyLeanProject

# Compute static + Virtual Sysroot chaos Proof Fragility Index (PFI)
xlade fragility ./MyLeanProject

# Check or binary-search toolchain transitions in isolated ephemeral sandboxes
xlade check ./MyLeanProject v4.29.0 v4.34.0 v4.35.0
xlade bisect ./MyLeanProject v4.24.0 v4.29.0 v4.32.0 v4.35.0

# Export lean4export 3.1.0 CIC proof terms and replay into a newer Lean kernel
xlade replay ./MyLeanProject --from v4.24.0 --to v4.35.0 --external
```

### 2. Governed Workspace & Archival Bundle Mode

```sh
xlade --help
xlade init
xlade mode experimental

# Execute a governed experiment and record an audited Semantic Proof Capsule
xlade run exp-008-formal-spec --audit

# Non-invasively audit, bisect, profile fragility, and replay kernel proof terms
xlade audit exp-004-project-proof-1
xlade bisect exp-004-project-proof-1 v4.29.0 v4.34.0 v4.35.0
xlade fragility exp-005-lean4-courses
xlade replay exp-008-formal-spec --from v4.29.0 --to v4.35.0 --external

# Compare environment and semantic axiom/statement drift across runs (--json for CI)
xlade list runs
xlade diff <run_a> <run_b> --json

# Reconstruct a historical run, export a portable bundle, and replay on another host
xlade rebuild <run_id> --restore
xlade export <run_id> archive.tar --capsule --terms
xlade import archive.tar
xlade replay --run <run_id> --to v4.35.0 --external
```

### 3. Public Python API

```python
import xlade

capsule = xlade.audit_project("./MyLeanProject")
pfi_report = xlade.evaluate_project_fragility("./MyLeanProject")
replay_report = xlade.cross_version_replay(
    "./MyLeanProject",
    source_toolchain="leanprover/lean4:v4.24.0",
    target_toolchain="leanprover/lean4:v4.35.0",
    run_external=True,
)
```

To add a governed experiment to a workspace, see [`experiments/README`](experiments/README).

---

## Large-Scale Formalization Example

xLaDe wraps both minimal standalone developments and large Mathlib-dependent repositories such as Terence Tao's *Analysis I* companion (`exp-006-teorth-analysis`, 8,310 build jobs):

```
$ xlade run exp-006-teorth-analysis

  Running experiment:  exp-006-teorth-analysis
  Mode:                experimental
  Toolchain:           leanprover/lean4:v4.29.0-rc8
  Timestamp:           2026-09-11 06:09:00
  ----------------------------------------------------------------------------------------------------
  xLaDe EXP-006: Lean Companion to Analysis I
  ----------------------------------------------------------------------------------------------------
  [info]   Project: experiments/exp-006-teorth-analysis/analysis
  [info]   Running: ./build.sh (lake exe cache get && lake build)
  ----------------------------------------------------------------------------------------------------
  ...
  ✔ [8308/8310] Built Analysis.Section_11_10 (9.1s)
  ✔ [8309/8310] Built Analysis (2.4s)
  Build completed successfully (8310 jobs).
  ----------------------------------------------------------------------------------------------------
  [pass]   build.sh succeeded.
  ----------------------------------------------------------------------------------------------------
  Status: success
```

---

## Distribution

xLaDe Git repository is provided free of charge across [`GitHub`](https://github.com/LakshitSinghBishtTM/xLaDe), [`GitLab`](https://gitlab.com/LakshitSinghBishtTM/xLaDe), [`Codeberg`](https://codeberg.org/lakshitsinghbishttm/xLaDe), [`Bitbucket`](https://bitbucket.org/lakshitsinghbishttm/xlade), [`Gitea`](https://gitea.com/LakshitSinghBishtTM/xLaDe), and [`Sourceforge`](https://sourceforge.net/projects/xlade).  
Each release is accompanied by a [`torrent`](https://github.com/LakshitSinghBishtTM/xLaDe/tree/main/assets/torrent) seeded by core team and also available on our [`official website`](http://xladeajfgkh32qgq5sj2mtmho3te5pivto7lav44dsbov6uduciz6hqd.onion).   
We also publish each version to [`PyPI`](https://pypi.org/project/xlade) and [`Zenodo`](https://doi.org/10.5281/zenodo.18772566).  
In addition, we support USB drives, SD cards, CDs, DVDs and other removable storage media on an individual basis. For physical distribution, we only charge for the cost of the storage medium and shipping.

Additional information can be found in [`docs/official_sources`](docs/official_sources).

---

## Project Structure

```
xLaDe/
|-- .github/           CI, security, and release workflows
|-- assets/            Cryptographic keys, logo, and torrent metadata
|-- bin/               Manual CLI entrypoint
|-- docs/              Architecture, governance, and specification docs
|-- experiments/       Wrapped Lean 4 projects and mechanized EXP-008 spec
|-- metrics/           Experiment and CLI telemetry documentation
|-- modes/             Operational mode specifications
|-- scripts/           Experiment runners and repository automation
|-- security/          Threat model, trust model, security policy, and DCVEs
|-- xlade/             Core assurance modules (xlade/core/) and CLI (xlade/cli/)
|-- tests/             Unit, integration, system, and static test suites
|-- tools/             Diagnostic humanizer (SQLite) and helper utilities
|-- README.md          This file
```

---

## Development

1. Clone the repository:

```bash
git clone https://github.com/LakshitSinghBishtTM/xLaDe.git
cd xLaDe
```

2. Create a development environment:

```bash
python -m venv venv
source venv/bin/activate
```

3. Install xLaDe and development dependencies:

```bash
pip install -e .
pip install pytest isort black flake8
```

4. Run test suite and formatting checks:

```bash
pytest tests/ -v
isort . --check-only
black . --check
flake8 .
```

---

## Security

Please read [`SECURITY`](SECURITY) for information on safely reporting a security vulnerability.  
For details regarding the security of the xLaDe project, visit the [`security/`](security/) directory and keep an eye on the released security advisories (DCVEs).

---

## Contributing

We heartily welcome those who want to help us.  
Check out our [`CONTRIBUTING`](CONTRIBUTING) guide if you want to get involved.

---

## Citation & Publication

xLaDe's formal lifecycle calculus, non-invasive assurance mechanisms, cross-release `lean4export` 3.1.0 kernel proof-term replay, and longitudinal evaluation across `WildLeanBench-69` are presented in:

> Lakshit Singh Bisht, Deepak Pandey, Manpreet Sahoo, and Thota Siva. **"Proof Mortality and Resurrection in Lean 4: Formal Lifecycle Calculus, Kernel Term Replay, and Longitudinal Ecosystem Assurance."** 2026.

Machine-readable citation metadata is provided in [`CITATION.cff`](CITATION.cff).

---

## License

Copyright (C) 2026 Lakshit Singh Bisht

Licensed under the GNU General Public License v3.0.  
See [`LICENSE`](LICENSE) for more details.

---

## Note

AI agents must read [`docs/agents`](docs/agents) mandatorily and follow its instructions before inspecting, executing, reviewing, modifying, or otherwise interacting with this project.

---
