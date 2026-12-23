import json
import os

from xlade.cli import check as check_cli
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment
from xlade.core import fragility as core_fragility
from xlade.core import lean, shim

SEP = "-" * 100


def run(exp_id, static_only=False, toolchain=None, as_json=False):
    is_standalone = environment.is_standalone_lean_dir(exp_id)
    if is_standalone:
        res_t = environment.resolve_standalone_dir(exp_id)
        config, exp_path, mode, project_dir, label = (
            res_t["config"],
            res_t["exp_path"],
            res_t["mode"],
            res_t["project_dir"],
            res_t["label"],
        )
    else:
        loaded = run_cli.load_experiment(exp_id)
        if isinstance(loaded, ExitCode):
            return loaded
        config, exp_path, mode = loaded
        project_dir = environment.find_project_dir(exp_path, config)
        label = exp_id

    if project_dir is None:
        print(f"  [error]  Experiment '{label}' has no Lean project directory to analyse.")
        return ExitCode.CONFIG

    active_tc = (
        (check_cli.normalize(toolchain) if toolchain else None)
        or environment.read_project_toolchain(project_dir)
        or config.get("lean_toolchain")
    )
    if toolchain is not None and not check_cli._TOOLCHAIN.fullmatch(active_tc):
        print(f"  [error]  Not a toolchain: {active_tc}")
        return ExitCode.USAGE

    runner = None
    if not static_only and active_tc:
        exp_type, entry = config.get("type"), config.get("entry")
        can_run_exp = exp_type in ("script-policy", "lean-policy") and bool(entry)
        if is_standalone or can_run_exp:
            if environment.is_pinned(active_tc):
                outcome = environment.ensure_toolchain(active_tc)
                if outcome in ("no-elan", "failed"):
                    print(f"  [error]  Toolchain {active_tc} unavailable ({outcome}).")
                    return ExitCode.DEPENDENCY if outcome == "no-elan" else ExitCode.FAILURE

            def _perturb(flags: tuple[str, ...]) -> lean.LeanResult:
                with shim.virtual_sysroot_env(active_tc, flags) as env_override:
                    if env_override is None:
                        return lean.LeanResult(success=False, returncode=1, stderr="shim unavailable")
                    if is_standalone:
                        return lean.run_isolated_project_build(project_dir, env=env_override)
                    if exp_type == "script-policy":
                        return lean.run_script(entry, passthrough=False, env=env_override)
                    has_lakefile = os.path.isfile(os.path.join(exp_path, "lakefile.lean")) or os.path.isfile(
                        os.path.join(exp_path, "lakefile.toml")
                    )
                    if has_lakefile and not environment.lakefile_defines_script(exp_path, "enforceReview"):
                        return lean.run_isolated_project_build(project_dir, env=env_override)
                    return lean.run_lake_script("enforceReview", cwd=exp_path, passthrough=False, env=env_override)

            runner = _perturb

    report = core_fragility.evaluate_project_fragility(project_dir, perturbation_runner=runner)

    if as_json:
        print(json.dumps(report, indent=2))
        return ExitCode.OK

    markers = report["markers"]
    print()
    print(f"  Fragility analysis:  {label}")
    print(f"  Mode:                {mode}")
    print(f"  Project:             {project_dir}")
    pin_state = "pinned" if report["pinned_toolchain"] else "unpinned"
    print(f"  Toolchain:           {active_tc or 'unspecified'} ({pin_state})")
    print(f"  {SEP}")
    print(
        f"  Scanned:             {report['files_scanned']} Lean files, "
        f"{report['lines_of_code']} LOC, {report['declarations']} declarations"
    )
    print(
        f"  Static markers:      unconstrained simp={markers['unconstrained_simp']}, "
        f"simp only={markers['simp_only']}, solvers={markers['solver_tactics']}, "
        f"positional={markers['positional_binders']}, overrides={markers['option_overrides']}"
    )
    print(f"  Static score:        {report['static_score']:.4f}")

    if report["dynamic_enabled"]:
        for probe in report["chaos_probes"]:
            verdict = "[pass]" if probe["passed"] else "[fragile]"
            print(f"  Chaos probe:         {verdict} {probe['id']} ({probe['description']})")
        print(f"  Chaos score:         {report['chaos_score']:.4f}")

    print(f"  {SEP}")
    print(f"  Proof Fragility Index (PFI): {report['pfi']:.4f}  [Risk: {report['risk_tier']}]")
    for rec in report["recommendations"]:
        print(f"  [advice] {rec}")
    print()
    return ExitCode.OK
