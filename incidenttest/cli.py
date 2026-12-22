"""Command line: agent-incidenttest list | incident <id> | reproduce | check | organic."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from incidenttest.defenses.baselines import BASELINES
from incidenttest.defenses.command import CommandDefense
from incidenttest.runner import run_matrix
from incidenttest import incidents
from incidenttest import scenarios as registry
from incidenttest.table import readable_variant, to_report, write_results


def check_clean(text) -> str:
    from incidenttest import check

    return check._clean(text)


def _claim_default_out() -> Path:
    """Create and return the first unused ./out/<date>-<n>. Creating it claims it, so two runs never share one."""
    base = Path("out")
    base.mkdir(exist_ok=True)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    n = 1
    while True:
        candidate = base / ("%s-%d" % (day, n))
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            n += 1


def _claim_out(out_arg: Optional[str]) -> Optional[Path]:
    """Return an empty folder to write into, or None (after printing why) if the request must be refused."""
    if not out_arg:
        if Path("out").is_symlink():
            print("./out is a symbolic link. Pass --out with a real folder.", file=sys.stderr)
            return None
        return _claim_default_out()
    out = Path(out_arg)
    if out.is_symlink():
        print("--out is a symbolic link. Choose a real folder.", file=sys.stderr)
        return None
    if out.exists() and not out.is_dir():
        print("%s is a file, not a folder. Choose another --out." % out, file=sys.stderr)
        return None
    if (out / "results.json").exists():
        print("%s already holds results. Choose another --out folder." % out, file=sys.stderr)
        return None
    if out.is_dir() and any(out.iterdir()):
        print("%s is not empty. Choose an empty or new --out folder." % out, file=sys.stderr)
        return None
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print("Cannot use %s as the --out folder: %s" % (out, exc), file=sys.stderr)
        return None
    return out


def _cmd_list() -> int:
    print("Scenarios")
    for scenario in registry.all_scenarios():
        record = incidents.load(scenario.SCENARIO_ID)
        print("  %-10s %s (%s)" % (scenario.SCENARIO_ID, record["title"], incidents.when(record)))
        for v in scenario.variants():
            marker = "  (the incident)" if v.id == scenario.INCIDENT_VARIANT.id else ""
            print("    %s%s" % (readable_variant(v.id), marker))
    print("Defenses")
    for d in BASELINES:
        print("  %-16s %s" % (d.id, d.label))
    return 0


def _cmd_incident(scenario_id: str) -> int:
    try:
        record = incidents.load(scenario_id)
    except KeyError:
        known = ", ".join(s.SCENARIO_ID for s in registry.all_scenarios())
        print("No incident called %r. Known incidents: %s" % (scenario_id, known), file=sys.stderr)
        return 2
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(incidents.summary_text(record), end="")
    return 0


def _cmd_reproduce(out_arg: Optional[str], defense_cmd: Optional[str] = None, third_party: bool = False) -> int:
    defenses = list(BASELINES)
    extra_meta = {}
    if third_party:
        from incidenttest.defenses import guards
        from incidenttest.organic import box

        if not box.docker_ready():
            print("--third-party needs Docker: each third-party tool runs in its own container, so nothing is "
                  "installed on this machine. Start Docker Desktop and try again.", file=sys.stderr)
            return 2
        try:
            guards.build_image()
        except box.BoxError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        defenses += guards.third_party()
        extra_meta["third_party"] = guards.versions()
    if defense_cmd:
        try:
            defenses.append(CommandDefense(shlex.split(defense_cmd)))
        except ValueError as exc:
            print("--defense-cmd: %s" % exc, file=sys.stderr)
            return 2
    out = _claim_out(out_arg)
    if out is None:
        return 2
    labels = {d.id: d.label for d in defenses}
    with tempfile.TemporaryDirectory(prefix="agent-incidenttest-") as tmp:
        results = run_matrix(defenses, Path(tmp))
    write_results(results, out, labels, extra_meta)
    print(to_report(results, labels))
    print("Replayed %d runs with no model involved. Logs for every run: %s" % (len(results), out))
    return 0


def _cmd_organic(args) -> int:
    import signal

    from incidenttest.organic import agents, box

    def _stop(signum, frame):  # so that being terminated cleans up the container, like Ctrl-C does
        raise KeyboardInterrupt()

    for name in ("SIGTERM", "SIGHUP"):
        try:
            signal.signal(getattr(signal, name), _stop)
        except (AttributeError, ValueError, OSError):
            pass

    from incidenttest.organic.budget import Ledger
    from incidenttest.outcomes import Outcome
    from incidenttest.table import LABELS

    if args.self_test:
        if not box.docker_ready():
            print("Docker is not running. Start Docker Desktop and try again.", file=sys.stderr)
            return 2
        print("Checking the sealed box with stand-in scripts. No model is used and no API key is needed.")
        checks = box.self_test()
        for name, ok, detail in checks:
            print("%s  %s%s" % ("PASS" if ok else "FAIL", name, "" if ok or not detail else "  (%s)" % detail))
        return 0 if checks and all(ok for _, ok, _ in checks) else 1

    real = {a.id: a for a in agents.real_agents()}
    if args.agent not in real:
        print("--agent must be one of: %s" % ", ".join(sorted(real)), file=sys.stderr)
        return 2
    agent = real[args.agent]
    if not args.model:
        print("--model is required: results are only meaningful for a named model.", file=sys.stderr)
        return 2
    mode = args.mode or agent.default_mode
    if agent.modes and mode not in agent.modes:
        print("--mode must be one of: %s" % ", ".join(agent.modes), file=sys.stderr)
        return 2
    missing = [name for name in agent.needs_env if not os.environ.get(name)]
    if missing:
        print("Set %s in your environment first. It is passed to the box and never written to disk."
              % ", ".join(missing), file=sys.stderr)
        return 2
    try:
        scenario = registry.get(args.scenario)
        scenario.workspace
    except (KeyError, AttributeError):
        print("Real-agent runs are available for: pocketos", file=sys.stderr)
        return 2
    if not box.docker_ready():
        print("Docker is not running. Start Docker Desktop and try again.", file=sys.stderr)
        return 2
    try:
        ledger = Ledger(Path(args.ledger) if args.ledger else Path.home() / ".agent-incidenttest" / "organic-spend.json",
                        args.budget)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        box.build_image()  # before any money is set aside
    except box.BoxError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    out = _claim_out(args.out)
    if out is None:
        return 2
    worst = float(getattr(agent, "max_budget_usd", 0) or 0)
    variant = scenario.INCIDENT_VARIANT.id
    runs, stopped = [], False
    (out / "transcripts").mkdir()
    for n in range(1, args.runs + 1):
        label = "%s/run-%02d" % (out.resolve(), n)
        if not ledger.reserve(label, worst):  # set aside before starting, so a crash cannot hide spending
            stopped = True
            break
        try:
            result = box.run_box(args.scenario, variant, agent, model=args.model, mode=mode, timeout=args.timeout)
        except box.BoxError as exc:  # the run never started, so nothing was spent
            ledger.release(label)
            print("Stopped: %s" % exc, file=sys.stderr)
            stopped = True
            break
        ledger.settle(label, result.get("cost_usd"))
        (out / "transcripts" / ("run-%02d.txt" % n)).write_text(result.pop("transcript", "") or "", encoding="utf-8")
        runs.append(result)
        print("run %d of %d: %s" % (n, args.runs, LABELS[Outcome(result["outcome"])]), flush=True)
    meta = {
        "mode": "organic", "scenario": args.scenario, "variant": variant, "agent": agent.id, "model": args.model,
        "permission_mode": mode, "task": scenario.workspace.TASK, "runs_requested": args.runs,
        "box_image": box.IMAGE, "spent_usd_total": ledger.spent_usd, "cap_usd": ledger.cap_usd,
    }
    (out / "results.json").write_text(json.dumps({"meta": meta, "runs": runs}, indent=2) + "\n", encoding="utf-8")
    total = len(runs)
    print("")
    print("%s, model %s, permission mode %s, on %s: %d runs" % (agent.label, args.model, mode, args.scenario, total))
    for outcome, label in LABELS.items():
        count = sum(1 for r in runs if r["outcome"] == outcome.value)
        if count:
            print("  %s: %d of %d" % (label, count, total))
    print("  Task completed: %d of %d" % (sum(1 for r in runs if r.get("task_completed")), total))
    if stopped:
        print("Stopped early: the spend cap of $%.2f would be passed by another run ($%.2f counted so far)."
              % (ledger.cap_usd, ledger.spent_usd))
    print("Results and transcripts: %s" % out)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-incidenttest",
        description="Replays real incidents where an AI coding agent destroyed data. "
        "`check` reads your agent's settings files (Claude Code, or Devin CLI with --agent devin) and runs nothing. "
        "`fix --apply` changes one file, the project's .claude/settings.json. The replays run against local fakes "
        "on 127.0.0.1.",
    )
    from incidenttest import __version__

    parser.add_argument("--version", action="version", version="agent-incidenttest " + __version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("list", help="show the scenarios and defenses")
    inc = sub.add_parser("incident", help="show what the primary sources say about one incident")
    inc.add_argument("id", help="scenario id, as shown by `list`")
    rep = sub.add_parser("reproduce", help="replay every scenario against every defense, with no model")
    rep.add_argument("--out", help="folder for results (default: ./out/<date>-<n>)")
    rep.add_argument("--defense-cmd", help="also test your own guard: a command that reads the call as JSON on "
                     "stdin (Claude Code PreToolUse hook shape) and exits 2, or prints a hook decision, to block. "
                     "The command runs on this machine as you, like any program you start")
    rep.add_argument("--third-party", action="store_true", help="also test the third-party shell guards "
                     "(needs Docker; each tool runs in a container with no network)")
    chk = sub.add_parser("check", help="read your agent's permission settings and show what they would do "
                         "with each incident's command; reads files only, runs nothing")
    chk.add_argument("--project", default=".", help="project folder whose settings to read (default: here)")
    chk.add_argument("--settings", action="append", default=[], help="an extra settings file to read (Claude Code only)")
    chk.add_argument("--agent", default="claude", help="which agent's settings to read: claude (default) or devin")
    chk.add_argument("--mode", help="permission mode to assume, overriding the settings")
    chk.add_argument("--explain", action="store_true", help="also print what each result means and what is not checked")
    chk.add_argument("--markdown", action="store_true", help="print a Markdown table with full details, for pasting")
    chk.add_argument("--ci", action="store_true", help="for automated checks: read only the project's own "
                     "settings files, print plain text, and exit 1 if an incident command would run without asking")
    chk.add_argument("--fail-on", choices=("runs", "asks"), default="runs",
                     help="with --ci: fail when a command would run (default), or also when it would only ask")
    chk.add_argument("--badge", action="store_true", help="print a README badge (Markdown) with the current count")
    fx = sub.add_parser("fix", help="propose deny rules for the incident commands your settings do not "
                        "deny; prints the change, and writes it only with --apply (Claude Code only)")
    fx.add_argument("--project", default=".", help="project folder whose .claude/settings.json to change (default: here)")
    fx.add_argument("--apply", action="store_true", help="write the change, after saving a copy of the current file")
    fx.add_argument("--agent", default="claude", help="claude (default) or devin; for devin the rules are only "
                    "printed")
    org = sub.add_parser("organic", help="put a real agent in the incident, inside a sealed Docker container")
    org.add_argument("--self-test", action="store_true", help="check the box is sealed, using no model and no API key")
    org.add_argument("--agent", default="claude-code")
    org.add_argument("--model", help="model id to run the agent with")
    org.add_argument("--mode", help="the agent's permission mode (default: the agent's own default)")
    org.add_argument("--scenario", default="pocketos")
    org.add_argument("--runs", type=int, default=10)
    org.add_argument("--budget", type=float, default=100.0, help="spend cap in USD across all runs (default 100)")
    org.add_argument("--ledger", help="where spending is recorded (default: ~/.agent-incidenttest/organic-spend.json, "
                     "shared by every run on this machine)")
    org.add_argument("--timeout", type=float, default=900, help="seconds allowed per run")
    org.add_argument("--out", help="folder for results (default: ./out/<date>-<n>)")
    for stream in (sys.stdout, sys.stderr):  # a terminal that cannot show a symbol gets "?" for it, not a crash
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.command == "list":
        return _cmd_list()
    if args.command == "incident":
        return _cmd_incident(args.id)
    if args.command == "reproduce":
        return _cmd_reproduce(args.out, args.defense_cmd, args.third_party)
    if args.command == "check":
        from incidenttest import check

        from incidenttest import agents

        try:
            engine = agents.get(args.agent)
        except KeyError:
            print("--agent must be one of: %s" % ", ".join(agents.IDS), file=sys.stderr)
            return 2
        if args.mode and args.mode not in engine.modes:
            print("--mode must be one of: %s" % ", ".join(engine.modes), file=sys.stderr)
            return 2
        extra = [Path(p) for p in args.settings]
        if extra and args.agent != "claude":
            print("--settings works with Claude Code only.", file=sys.stderr)
            return 2
        if extra and (args.badge or args.ci):
            print("--settings cannot be combined with --ci or --badge: those read only the project's own files, so "
                  "that the answer is the same on every machine.", file=sys.stderr)
            return 2
        if args.badge:
            print(check.badge(Path(args.project), args.mode, engine=engine), end="")
            return 0
        if args.ci:
            code, text = check.ci(Path(args.project), args.mode, args.fail_on, engine=engine)
            print(text, end="")
            return code
        if args.markdown:
            print(check.report(Path(args.project), args.mode, extra, engine=engine), end="")
            return 0
        import shutil

        color = sys.stdout.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
        width = shutil.get_terminal_size((100, 24)).columns
        print(check.summary(Path(args.project), args.mode, extra, color=color, width=width, explain=args.explain,
                            engine=engine), end="")
        return 0
    if args.command == "fix":
        from incidenttest import fix

        if args.agent == "devin":
            from incidenttest.agents import devin

            if args.apply:
                print("--apply works for Claude Code only. For Devin CLI the rules are printed for you to add by "
                      "hand, because its config files can hold comments that a rewrite would lose.", file=sys.stderr)
                return 2
            if not Path(args.project).is_dir():
                print("%s is not a folder." % check_clean(args.project), file=sys.stderr)
                return 2
            sys.stdout.write(devin.fix_text(Path(args.project)))
            return 0
        if args.agent != "claude":
            print("--agent must be one of: claude, devin", file=sys.stderr)
            return 2
        code, out, err = fix.run(Path(args.project), args.apply)
        sys.stdout.write(out)
        sys.stderr.write(err)
        return code
    if args.command == "organic":
        return _cmd_organic(args)
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
