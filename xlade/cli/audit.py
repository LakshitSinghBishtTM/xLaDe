import json

from xlade.cli import check as check_cli
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import audit as core_audit
from xlade.core import environment

SEP = "-" * 100


def _resolve(exp_or_dir):
    if environment.is_standalone_lean_dir(exp_or_dir):
        resolved = environment.resolve_standalone_dir(exp_or_dir)
        return resolved["config"], resolved["exp_path"], resolved["mode"], resolved["project_dir"], resolved["label"]
    loaded = run_cli.load_experiment(exp_or_dir)
    if isinstance(loaded, ExitCode):
        return loaded
    config, exp_path, mode = loaded
    return config, exp_path, mode, environment.find_project_dir(exp_path, config), exp_or_dir


def run(exp_id, fresh=False, toolchain=None, as_json=False):
    resolved = _resolve(exp_id)
    if isinstance(resolved, ExitCode):
        return resolved
    config, exp_path, mode, project_dir, label = resolved

    if project_dir is None:
        print(f"  [error]  Experiment '{label}' has no Lean project directory to audit.")
        return ExitCode.CONFIG

    resolved_tc = None
    if toolchain is not None:
        resolved_tc = check_cli.normalize(toolchain)
        if not check_cli._TOOLCHAIN.fullmatch(resolved_tc):
            print(f"  [error]  Not a toolchain: {resolved_tc}")
            print("           Try something like v4.29.0 or leanprover/lean4:v4.29.0.")
            return ExitCode.USAGE
        outcome = environment.ensure_toolchain(resolved_tc)
        if outcome == "no-elan":
            print("  [error]  elan not found -- cannot switch toolchains.")
            return ExitCode.DEPENDENCY
        if outcome == "failed":
            print(f"  [error]  elan could not install {resolved_tc}.")
            return ExitCode.FAILURE

    capsule = core_audit.audit_project(
        project_dir,
        toolchain=resolved_tc,
        fresh=fresh,
    )

    if as_json:
        print(json.dumps(capsule, indent=2))
        return ExitCode.OK if capsule.get("sound") else ExitCode.FAILURE

    active_tc = (
        resolved_tc or environment.read_project_toolchain(project_dir) or config.get("lean_toolchain", "unknown")
    )
    print()
    print(f"  Auditing target:     {label}")
    print(f"  Mode:                {mode}")
    print(f"  Project:             {project_dir}")
    print(f"  Toolchain:           {active_tc}")
    print(f"  {SEP}")

    if "error" in capsule:
        print(f"  [error]  {capsule['error']}")
        print(f"  {SEP}")
        print("  Status: failed")
        print()
        return ExitCode.FAILURE

    counts = capsule["counts"]
    axioms = capsule["axioms"]
    replay = capsule["leanchecker"]
    hazards = capsule["trust_hazards"]

    print(f"  Modules audited:     {len(capsule['modules'])} ({', '.join(capsule['modules'][:6])})")
    print(
        f"  Declarations:        {counts['user_theorems']} user theorems "
        f"({counts['theorems_total']} total), {counts['definitions']} defs, {counts['inductives']} inductives"
    )
    print(f"  Axiom footprint:     {', '.join(axioms) if axioms else 'none (pure constructive)'}")
    if replay["checked"]:
        tag = "[pass]" if replay["passed"] else "[fail]"
        scope = "fresh replay" if replay["fresh"] else "module replay"
        print(f"  Kernel replay:       {tag} leanchecker ({scope}: {replay['detail']})")
    else:
        print(f"  Kernel replay:       [skip] {replay['detail']}")
    print(f"  Semantic digest:     {capsule['semantic_sha256'][:24]}...")

    if hazards:
        print(f"  {SEP}")
        for hazard in hazards:
            print(f"  [hazard] {hazard}")

    print(f"  {SEP}")
    sound = capsule.get("sound", False)
    print(f"  Status: {'sound' if sound else 'unsound'}")
    print()
    return ExitCode.OK if sound else ExitCode.FAILURE
