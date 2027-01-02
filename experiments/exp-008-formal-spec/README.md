# EXP-008: Mechanized Proof Lifecycle & Non-Interference Specification

## Overview

`EXP-008` contains the machine-checked Lean 4 specification (`XladeSpec.lean`, 660 lines, 13 zero-`sorry` theorems) modeling xLaDe's lifecycle architecture as an abstract state-machine calculus over arbitrary elaborator and kernel verification predicates:

1. **Elaborator–Kernel Factorisation & Four-Class Proof Mortality Calculus (`Theorems 1–4`)**:
   - Proves exhaustive, pairwise-disjoint 5-way partitioning of toolchain transitions (`alive`, `typeI_surface`, `typeII_optionRecoverable`, `typeIII_structural`, `typeIV_silentSemantic`).
   - Proves constructively that `exit_code = 0` (`buildExitZero`) is unsound for semantic reproducibility under Type-IV silent axiom/statement drift, while `semanticPreserved` (`xlade audit`) guarantees kernel acceptance, statement identity, and absence of axiom inflation.
   - Proves soundness of kernel-capsule replay under Type-I surface mortality and non-invasive option shims under Type-II mortality.
2. **Discrete Intermediate-Value Toolchain Bisection (`Theorems 5–7`)**:
   - Proves that binary toolchain bisection (`bisectStep`) locates an exact atomic `pass -> fail` transition `f i = true ∧ f (i + 1) = false` even in the presence of non-monotone compiler regressions, achieves global uniqueness under monotone decay, and strictly shrinks search intervals across iterated shim-bisection rounds.
3. **Workspace Observational Non-Interference & Governance (`Theorems 8–10`)**:
   - Proves that arbitrary command sequences preserve wrapped project immutability (`execSeq_preserves_projectTree`), enforce mode isolation (`stable_mode_isolates_experimental_runs`), and retract cleanly under `xlade clean`.
4. **Three-Tier Cross-Version Kernel Term Replay & Multi-Kernel Consensus (`Theorems 11–13`)**:
   - Proves inductive completeness and soundness of topological `lean4export` DAG admission (`replayDag_all_verified`), conservative extension of `overlay` replay by `bridged` stdlib lemma polyfilling (`bridged_conservatively_extends_overlay`), and multi-kernel ensemble consensus soundness (`multi_kernel_consensus_sound`).

## Verification

Run through xLaDe:

```sh
xlade mode experimental
xlade run exp-008-formal-spec
```

Or verify directly with Lake and `leanchecker`:

```sh
cd experiments/exp-008-formal-spec
lake build
lake env leanchecker --fresh XladeSpec
```
