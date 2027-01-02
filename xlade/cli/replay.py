import json
import os

from xlade.cli import check as check_cli
from xlade.cli import run as run_cli
from xlade.cli.exitcodes import ExitCode
from xlade.core import environment
from xlade.core import replay as core_replay
from xlade.core import runs

SEP = "-" * 100
VALID_MODE_ARGS = ("overlay", "bridged", "foundation", "all")


def _resolve_tc(tc_arg):
    if tc_arg is None:
        return None
    resolved = check_cli.normalize(tc_arg)
    if not check_cli._TOOLCHAIN.fullmatch(resolved):
        print(f"  [error]  Not a toolchain: {resolved}")
        print("           Try something like v4.29.0 or leanprover/lean4:v4.35.0.")
        return ExitCode.USAGE
    outcome = environment.ensure_toolchain(resolved)
    if outcome == "no-elan":
        print("  [error]  elan not found -- cannot switch toolchains.")
        return ExitCode.DEPENDENCY
    if outcome == "failed":
        print(f"  [error]  elan could not install {resolved}.")
        return ExitCode.FAILURE
    return resolved


def run(
    exp_id=None,
    source_toolchain=None,
    target_toolchain=None,
    mode="all",
    run_external=False,
    save_path=None,
    archive_path=None,
    as_json=False,
    run_id=None,
):
    if mode not in VALID_MODE_ARGS:
        print(f"  [error]  Invalid replay mode: '{mode}' (expected overlay, bridged, foundation, or all).")
        return ExitCode.USAGE

    modes = core_replay.REPLAY_MODES if mode == "all" else (mode,)

    resolved_target = _resolve_tc(target_toolchain)
    if isinstance(resolved_target, ExitCode):
        return resolved_target

    if run_id is not None:
        if not os.path.isdir(".xlade"):
            print("  [error]  Workspace not initialised.")
            print("           Run 'xlade init' in this project.")
            return ExitCode.ENVIRONMENT
        try:
            record = runs.load(run_id)
        except ValueError as exc:
            print(f"  [error]  {exc}")
            return ExitCode.USAGE
        if record is None:
            print(f"  [error]  Run not found: {run_id}")
            return ExitCode.USAGE
        stored_terms = record.get("terms_archive")
        if isinstance(stored_terms, str) and os.path.isfile(stored_terms):
            archive_path = stored_terms
        else:
            rec_env = record.get("environment") or {}
            rec_dir = rec_env.get("project_dir")
            if rec_dir and os.path.isdir(rec_dir):
                exp_id = rec_dir
                if source_toolchain is None:
                    source_toolchain = rec_env.get("toolchain")
            elif record.get("experiment_id") and os.path.isfile(
                os.path.join("experiments", record["experiment_id"], "experiment.toml")
            ):
                exp_id = record["experiment_id"]
                if source_toolchain is None:
                    source_toolchain = rec_env.get("toolchain")
            else:
                print(f"  [error]  Run {run_id} has neither stored kernel proof terms nor a local project directory.")
                return ExitCode.ENVIRONMENT

    if archive_path is not None:
        report = core_replay.replay_archive(
            archive_path,
            target_toolchain=resolved_target,
            modes=modes,
            run_external=run_external,
        )
        if as_json:
            print(json.dumps(report, indent=2))
            return ExitCode.OK if report.get("any_mode_passed") else ExitCode.FAILURE
        return _print_archive_report(archive_path, resolved_target, report)

    if environment.is_standalone_lean_dir(exp_id):
        res_t = environment.resolve_standalone_dir(exp_id)
        config, exp_path, active_mode, project_dir, label = (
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
        config, exp_path, active_mode = loaded
        project_dir = environment.find_project_dir(exp_path, config)
        label = exp_id

    if project_dir is None:
        print(f"  [error]  Experiment '{label}' has no Lean project directory for kernel term replay.")
        return ExitCode.CONFIG

    resolved_source = _resolve_tc(source_toolchain)
    if isinstance(resolved_source, ExitCode):
        return resolved_source

    effective_source = (
        resolved_source or environment.read_project_toolchain(project_dir) or config.get("lean_toolchain")
    )

    report = core_replay.cross_version_replay(
        project_dir,
        source_toolchain=effective_source,
        target_toolchain=resolved_target,
        modes=modes,
        run_external=run_external,
        keep_archive_path=save_path,
        check_target_surface=bool(resolved_target),
    )

    if as_json:
        print(json.dumps(report, indent=2))
        any_ok = any(m.get("passed", False) for m in report.get("modes", {}).values())
        return ExitCode.OK if (report.get("exported") and any_ok) else ExitCode.FAILURE

    return _print_cross_report(label, active_mode, project_dir, effective_source, resolved_target, report)


def _print_mode_lines(modes_dict):
    for m_name, m_res in modes_dict.items():
        if "error" in m_res and "project_declarations_accepted" not in m_res:
            print(f"  [{m_name:<10}] [fail] {m_res['error']}")
            continue
        tag = "[pass]" if m_res.get("passed") else "[part]"
        p_ok = m_res.get("project_declarations_accepted", 0)
        p_tot = p_ok + m_res.get("project_declarations_rejected", 0)
        t_ok = m_res.get("theorems_accepted", 0)
        t_tot = t_ok + m_res.get("theorems_rejected", 0)
        poly = m_res.get("polyfills_injected", 0)
        ms = m_res.get("elapsed_ms", 0)
        poly_note = f", +{poly} polyfills" if poly else ""
        print(
            f"  [{m_name:<10}] {tag} {t_ok}/{t_tot} theorems, "
            f"{p_ok}/{p_tot} project decls verified in {ms} ms{poly_note}"
        )


def _print_external_lines(ext_dict):
    if not ext_dict:
        return
    print(f"  {SEP}")
    for name, info in ext_dict.items():
        if not info.get("available"):
            print(f"  [ext:{name:<11}] [skip] {info.get('detail', 'unavailable')}")
        else:
            tag = "[pass]" if info.get("passed") else "[fail]"
            ms = info.get("elapsed_ms", 0)
            print(f"  [ext:{name:<11}] {tag} ({ms} ms) {info.get('detail', '')}")


def _print_archive_report(archive_path, target_tc, report):
    print()
    print(f"  Kernel term replay:  {archive_path}")
    print(f"  Target toolchain:    {target_tc or 'active default'}")
    print(f"  {SEP}")
    if not report.get("replayed"):
        print(f"  [error]  {report.get('error', 'replay failed')}")
        print()
        return ExitCode.FAILURE
    _print_mode_lines(report.get("modes", {}))
    _print_external_lines(report.get("external_checkers", {}))
    print(f"  {SEP}")
    ok = report.get("any_mode_passed", False)
    print(f"  Status: {'verified' if ok else 'failed'}")
    print()
    return ExitCode.OK if ok else ExitCode.FAILURE


def _print_cross_report(exp_id, active_mode, project_dir, source_tc, target_tc, report):
    print()
    print(f"  Kernel term replay:  {exp_id}")
    print(f"  Mode:                {active_mode}")
    print(f"  Project:             {project_dir}")
    print(f"  Source toolchain:    {source_tc or 'default'}")
    print(f"  Target toolchain:    {target_tc or 'active default'}")
    print(f"  {SEP}")

    if not report.get("exported"):
        print(f"  [error]  {report.get('error', 'export failed')}")
        print(f"  {SEP}")
        print("  Status: failed")
        print()
        return ExitCode.FAILURE

    exp = report["export"]
    print(
        f"  Exported CIC DAG:    {exp['closure_declarations']} closure decls, "
        f"{exp['dag_expr_nodes']} expr nodes ({exp['format']}, {exp['elapsed_ms']} ms)"
    )
    print(
        f"  Project slice:       {exp['user_theorem_count']} user theorems "
        f"({exp['theorems_total']} total thms, {exp['project_declarations']} project decls)"
    )
    if exp.get("archive_path"):
        print(f"  Saved archive:       {exp['archive_path']}")
    if target_tc:
        surf = "builds cleanly" if report.get("target_surface_builds") else "FAILED (surface elaborator rot)"
        print(f"  Target surface:      {surf}")
    print(f"  {SEP}")
    _print_mode_lines(report.get("modes", {}))
    _print_external_lines(report.get("external_checkers", {}))
    print(f"  {SEP}")
    print(f"  Diagnosis:           {report.get('mortality_diagnosis', 'unknown')}")
    any_ok = any(m.get("passed", False) for m in report.get("modes", {}).values())
    print(f"  Status: {'verified' if any_ok else 'failed'}")
    print()
    return ExitCode.OK if any_ok else ExitCode.FAILURE
