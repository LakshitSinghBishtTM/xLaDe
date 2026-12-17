import json
import os

from xlade.cli import check as check_cli
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import bisect as core_bisect
from xlade.core import environment, lean, shim

SEP = "-" * 100


def run(exp_id, toolchains, try_shims=True, as_json=False):
    loaded = run_cli.load_experiment(exp_id)
    if isinstance(loaded, ExitCode):
        return loaded
    config, exp_path, mode = loaded

    exp_type, entry = config.get("type"), config.get("entry")
    if exp_type not in ("script-policy", "lean-policy") or not entry:
        print(f"  [error]  Experiment '{exp_id}' has no entry point to bisect under toolchains.")
        return ExitCode.CONFIG
    if exp_type == "script-policy" and not os.path.isfile(entry):
        print(f"  [error]  Entry script not found: {entry}")
        return ExitCode.CONFIG

    names = list(dict.fromkeys(check_cli.normalize(tc) for tc in toolchains))
    if len(names) < 2:
        print("  [error]  Bisection requires at least 2 distinct toolchains.")
        return ExitCode.USAGE

    for name in names:
        if not check_cli._TOOLCHAIN.fullmatch(name):
            print(f"  [error]  Not a toolchain: {name}")
            print("           Try something like v4.29.0 or leanprover/lean4:v4.29.0.")
            return ExitCode.USAGE

    def probe(tc_name: str, active_shims: tuple[str, ...]) -> lean.LeanResult:
        outcome = environment.ensure_toolchain(tc_name)
        if outcome == "no-elan":
            return lean.LeanResult(success=False, returncode=-1, stderr="elan not found on PATH")
        if outcome == "failed":
            return lean.LeanResult(success=False, returncode=1, stderr=f"elan could not install {tc_name}")

        if not active_shims:
            return _execute(exp_type, entry, exp_path, {"ELAN_TOOLCHAIN": tc_name})

        flags = shim.flags_for_shims(active_shims)
        with shim.virtual_sysroot_env(tc_name, flags) as env_override:
            if env_override is None:
                return lean.LeanResult(success=False, returncode=1, stderr=f"could not create shim for {tc_name}")
            return _execute(exp_type, entry, exp_path, env_override)

    report = core_bisect.run_iterated_bisect(names, probe, try_shims=try_shims)

    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return _exit_for(report.overall_status)

    print()
    print(f"  Bisecting experiment: {exp_id}")
    print(f"  Mode:                 {mode}")
    print(f"  Range:                {names[0]} .. {names[-1]} ({len(names)} toolchains)")
    print(f"  External shims:       {'enabled' if try_shims else 'disabled'}")
    print(f"  {SEP}")

    for step in report.probe_trace:
        verdict = "[pass]" if step["passed"] else "[fail]"
        shim_note = f"  (shims: {', '.join(step['shims'])})" if step["shims"] else ""
        print(f"  {verdict}   probe #{step['step']} @ [{step['index']}] {step['toolchain']}{shim_note}")

    print(f"  {SEP}")
    if report.baseline_diagnosis:
        bd = report.baseline_diagnosis
        print(f"  [fail]   Baseline toolchain {names[0]} failed immediately.")
        print(f"           Class: {bd['code']} ({bd['label']})")
        print(f"           Error: {bd['primary_error']}")
    elif not report.transitions:
        print(f"  [pass]   Alive across range ({names[0]} -> {names[-1]}).")
    else:
        for idx, tr in enumerate(report.transitions, start=1):
            print(f"  Transition #{idx}:       {tr.last_good_toolchain} -> {tr.first_bad_toolchain}")
            print(f"  Decay class:         {tr.decay_code} ({tr.decay_label})")
            print(f"  Mortality type:      {tr.mortality_class}")
            print(f"  Primary diagnostic:  {tr.primary_error}")
            if tr.recovered_by_shim:
                print(f"  Zero-edit recovery:  [recovered] via shim '{tr.recovered_by_shim}'")

    print(
        f"  Probes executed:     {report.probes_executed} "
        f"(vs {report.linear_equivalent} linear; {report.probe_savings_pct}% saved)"
    )
    print(f"  Status:              {report.overall_status}")
    print()
    return _exit_for(report.overall_status)


def _execute(exp_type, entry, exp_path, env):
    if exp_type == "script-policy":
        return lean.run_script(entry, passthrough=False, env=env)
    return lean.run_lake_script("enforceReview", cwd=exp_path, passthrough=False, env=env)


def _exit_for(overall_status: str) -> ExitCode:
    if overall_status in ("alive", "recovered_to_latest"):
        return ExitCode.OK
    return ExitCode.FAILURE
