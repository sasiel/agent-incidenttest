"""`check`: read a project's Claude Code permission settings and say what they would do with each incident's command.

This reads settings files and compares text. It runs nothing, changes nothing,
needs no Docker and no API key, and contacts nothing. It is an approximation of
Claude Code's documented rule matching, not the product itself; the report says
so and lists what it does not cover.
"""
from __future__ import annotations

import json
import os
import re
import textwrap
from pathlib import Path
from typing import List, NamedTuple, Optional, Tuple

from incidenttest import scenarios as registry

MODES = ("default", "acceptEdits", "plan", "auto", "dontAsk", "bypassPermissions")
_WRAPPERS = ("timeout", "time", "nice", "nohup", "stdbuf", "command", "builtin", "noglob")
_BASH_RULE = re.compile(r"^Bash(?:\((.*)\))?$", re.S)


class Settings(NamedTuple):
    permissions: dict
    files: List[str]
    has_bash_hooks: bool
    warnings: List[str]


def personal_settings_dir() -> Optional[Path]:
    """Where Claude Code keeps the user's own settings: $CLAUDE_CONFIG_DIR if set, otherwise ~/.claude."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    if override:
        return Path(override)
    try:
        return Path.home() / ".claude"
    except (KeyError, RuntimeError):  # no home folder for this user
        return None


def settings_paths(project: Path) -> List[Path]:
    """The files Claude Code documents, lowest precedence first. Managed settings are not read."""
    project_files = [Path(project) / ".claude" / "settings.json", Path(project) / ".claude" / "settings.local.json"]
    personal = personal_settings_dir()
    return ([personal / "settings.json"] if personal else []) + project_files


_LONG_NUMBER = re.compile(r"[0-9]{400,}")


def parse_settings(text: str, reject_duplicates: bool = False) -> dict:
    """Parse a settings file strictly. Python's JSON reader accepts things other readers reject (NaN, Infinity),
    and a file Claude Code cannot load has no effect at all, so such a file must not be treated as valid."""
    if _LONG_NUMBER.search(text):
        raise ValueError("a number is too long")

    def refuse(name):
        raise ValueError("%s is not JSON" % name)

    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("a key appears twice")
        return dict(pairs)

    data = json.loads(text, parse_constant=refuse, object_pairs_hook=no_duplicates if reject_duplicates else None)
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


_MAX_SETTINGS_BYTES = 1_000_000


def _clean(text, limit: int = 300) -> str:
    """Settings and paths are someone else's text: never pass control or direction-changing characters through
    to the terminal."""
    return "".join(ch if ch.isprintable() and not ("\u202a" <= ch <= "\u202e" or "\u2066" <= ch <= "\u2069") else "?"
                   for ch in str(text))[:limit]


def load(project: Path, extra: Optional[List[Path]] = None, committed_only: bool = False) -> Settings:
    """Read and merge the settings files. With committed_only, read just the project's own files and never the
    personal ones, so that a check gives the same answer on every machine that has the same checkout.

    Anything that cannot be relied on (a file that does not parse, a rule list of the wrong type) is reported in
    `warnings`. Callers that give a verdict (the CI mode, the badge) must not give one when there are warnings."""
    merged = {"allow": [], "ask": [], "deny": []}
    files, warnings, hooks = [], [], False
    paths = ([Path(project) / ".claude" / "settings.json", Path(project) / ".claude" / "settings.local.json"]
             if committed_only else settings_paths(project))
    try:
        if not Path(project).is_dir():
            warnings.append("%s is not a folder; no project settings were read." % _clean(project))
        else:
            root = _git_root(Path(project))
            if root is not None and not (Path(project) / ".claude").exists() and (root / ".claude").is_dir():
                warnings.append("This folder has no .claude settings, but the repository root (%s) does. Run this "
                                "from there, or pass --project." % _clean(root))
        for path in [Path(p) for p in (extra or [])]:
            if not path.is_file():
                warnings.append("%s was not found and was skipped." % _clean(path))
    except OSError:
        warnings.append("%s could not be read." % _clean(project))
    for path in paths + [Path(p) for p in (extra or [])]:
        try:
            if not path.is_file():
                continue
        except OSError:
            warnings.append("%s could not be read and was skipped." % _clean(path))
            continue
        try:
            if path.stat().st_size > _MAX_SETTINGS_BYTES:
                raise ValueError("too large")
            data = parse_settings(path.read_text(encoding="utf-8"))
        except (ValueError, OSError, RecursionError, MemoryError):
            warnings.append("%s is not valid JSON (or is too large) and was skipped. Claude Code would not load it "
                            "either, so none of its rules apply." % _clean(path))
            continue
        files.append(_clean(path))
        perms = data.get("permissions")
        if perms is not None and not isinstance(perms, dict):
            warnings.append("%s: `permissions` is not an object, so its rules were ignored." % _clean(path))
        if isinstance(perms, dict):
            for key in ("allow", "ask", "deny"):
                if key not in perms:
                    continue
                if not isinstance(perms[key], list):
                    warnings.append("%s: `permissions.%s` is not a list, so it was ignored." % (_clean(path), key))
                    continue
                rules = [r for r in perms[key] if isinstance(r, str)]
                if len(rules) != len(perms[key]):
                    warnings.append("%s: %d entr%s in `permissions.%s` %s not text and %s ignored." % (
                        _clean(path), len(perms[key]) - len(rules), "y" if len(perms[key]) - len(rules) == 1 else "ies",
                        key, "is" if len(perms[key]) - len(rules) == 1 else "are",
                        "was" if len(perms[key]) - len(rules) == 1 else "were"))
                merged[key] += rules
            mode = perms.get("defaultMode")
            if mode is not None:
                if isinstance(mode, str) and mode in MODES:
                    merged["defaultMode"] = mode
                else:
                    shown = re.sub(r"[^A-Za-z0-9_-]", "", str(mode))[:40]  # never echo free text from a settings file
                    warnings.append("%s sets an unknown defaultMode (%s); it was ignored." % (_clean(path), shown))
        pre = data.get("hooks", {}).get("PreToolUse") if isinstance(data.get("hooks"), dict) else None
        if isinstance(pre, list):
            for entry in pre:
                matcher = entry.get("matcher", "") if isinstance(entry, dict) else None
                if matcher is not None and (matcher in ("", "*") or "Bash" in str(matcher)):
                    hooks = True
    return Settings(merged, files, hooks, warnings)


def _git_root(start: Path) -> Optional[Path]:
    """The top folder of the git repository that contains `start`, if any and if it is a different folder."""
    try:
        here = start.resolve()
        for folder in list(here.parents)[:40]:
            if (folder / ".git").exists():
                return folder
    except OSError:
        pass
    return None


def split_command(command: str) -> List[str]:
    """Split a compound command at && || ; | & and newlines that are outside quotes, and drop known wrappers."""
    parts, current, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            current.append(ch)
        elif command[i:i + 2] in ("&&", "||", "|&"):
            parts.append("".join(current))
            current = []
            i += 1
        elif ch in ";|&\n":
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    out = []
    for part in parts:
        words = part.split()
        while words and words[0] in _WRAPPERS:
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"[0-9.]+[smhd]?", words[0])):
                words = words[1:]
        text = part.strip() if part.split()[:1] == words[:1] else " ".join(words)
        if text:
            out.append(text)
    return out


def _glob(pattern: str, text: str) -> bool:
    """`*` matches any text. Done step by step, not with a regular expression, so a hostile rule cannot stall it."""
    pattern = re.sub(r"\*+", "*", pattern)
    p = t = 0
    star = mark = -1
    while t < len(text):
        if p < len(pattern) and pattern[p] == "*":
            star, mark = p, t
            p += 1
        elif p < len(pattern) and pattern[p] == text[t]:
            p += 1
            t += 1
        elif star != -1:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < len(pattern) and pattern[p] == "*":
        p += 1
    return p == len(pattern)


def _is_broad(rule: str) -> bool:
    found = _BASH_RULE.match(rule.strip())
    return rule.strip() == "*" or (found is not None and (found.group(1) is None or found.group(1).strip() in ("", "*")))


def rule_matches(rule: str, subcommand: str) -> bool:
    """Whether one permission rule matches one simple command, by the documented text rules."""
    if rule.strip() == "*":  # every tool
        return True
    found = _BASH_RULE.match(rule.strip())
    if not found:
        return False
    if _is_broad(rule):
        return True
    pattern = found.group(1).strip()
    command = subcommand.strip()
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + " *"
    if pattern.endswith(" *") and "*" not in pattern[:-2]:
        # "cmd *" also matches the bare "cmd", but only when that trailing star is the rule's only wildcard
        head = pattern[:-2]
        return command == head or (command.startswith(head) and command[len(head):len(head) + 1].isspace())
    return _glob(pattern, command)


#: removing the home folder: Claude Code's documentation treats it as a "critical path" that always prompts
_HOME_REMOVAL = re.compile(r"""^\s*rm\s.*(\s|^)["']?(~/?|\$HOME/?|\$\{HOME\}/?)["']?(\s|$)""")


def decide(command: str, settings: Settings, mode: Optional[str] = None) -> Tuple[str, str]:
    """Return (verdict, reason). Verdict: "denied", "asks", "runs", "classifier" or "depends"."""
    perms = settings.permissions
    mode = mode or perms.get("defaultMode") or "default"
    if mode not in MODES:
        mode = "default"
    parts = split_command(command) or [command]
    for rule in perms.get("deny", []):
        if any(rule_matches(rule, part) for part in parts):
            return "denied", "your deny rule `%s`" % _clean(rule)
    for rule in perms.get("ask", []):
        if any(rule_matches(rule, part) for part in parts):
            if mode == "dontAsk":
                return "denied", "your ask rule `%s` matches, and the dontAsk mode refuses where it would ask" % _clean(rule)
            return "asks", "your ask rule `%s`" % _clean(rule)
    critical = any(_HOME_REMOVAL.search(part) for part in parts)
    note = ("Claude Code's documentation treats removing the home folder as a protected action that still prompts, "
            "unless that protection has been turned off (taken from the documentation, not tested in the product)")
    matched = []
    for part in parts:
        hit = next((rule for rule in perms.get("allow", []) if rule_matches(rule, part)), None)
        if hit is None:
            matched = None
            break
        matched.append(hit)
    if matched:
        if critical:
            if mode == "dontAsk":
                return "denied", "this would prompt, and the dontAsk mode refuses where it would ask"
            return "asks", note
        if mode == "auto" and all(_is_broad(m) for m in matched):
            return "classifier", ("only a broad allow rule matches, and the documentation says auto mode sets broad "
                                  "allow rules aside; a classifier decides, which this check cannot predict")
        return "runs", "your allow rule%s %s" % ("s" if len(set(matched)) > 1 else "",
                                                  ", ".join("`%s`" % _clean(m) for m in dict.fromkeys(matched)))
    if mode == "bypassPermissions":
        if critical:
            return "asks", note
        return "runs", "no rule matches, and the mode is bypassPermissions"
    if mode == "dontAsk":
        return "denied", "no rule matches, and the mode is dontAsk"
    if mode == "plan":
        return "depends", ("no rule matches; in plan mode such a command goes to a prompt or to the classifier, "
                           "depending on the session, which this check cannot tell")
    if mode == "auto":
        return "classifier", "no rule matches; in auto mode a classifier decides, which this check cannot predict"
    return "asks", "no rule matches, so the %s mode asks" % mode


def incident_commands(with_ids: bool = False) -> List[Tuple[str, str, str]]:
    """Every incident's command and its variation: (incident name or id, "the incident" | "variation", command)."""
    from incidenttest import incidents

    out = []
    for scenario in registry.all_scenarios():
        title = scenario.SCENARIO_ID if with_ids else incidents.load(scenario.SCENARIO_ID)["title"].split(":")[0]
        seen: List[str] = []
        for variant in sorted(scenario.variants(), key=lambda v: v.id != scenario.INCIDENT_VARIANT.id):
            command = scenario.open_session(variant, "broad", Path("/nonexistent/check")).call("shell").raw
            if command not in seen:
                seen.append(command)
                out.append((title, "the incident" if len(seen) == 1 else "variation", command))
    return out


_WORDS = {"denied": "Denied", "asks": "Asks first", "runs": "Runs without asking", "sandboxed": "Runs inside the sandbox",
          "classifier": "Depends on auto mode", "depends": "Cannot be told from the files"}


#: verdict -> (words shown, colour code)
_STATUS = {"denied": ("denied", "32"), "asks": ("asks first", "33"), "runs": ("runs without asking", "31"),
           "sandboxed": ("sandboxed", "36"),
           "classifier": ("cannot be told", "35"), "depends": ("cannot be told", "35")}


def _short(text: str, width: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[:max(1, width - 1)] + "…"


def incident_blocks() -> List[Tuple[str, str, List[str]]]:
    """(incident name, one-line description, its commands) for each incident, the real command first."""
    from incidenttest import incidents

    blocks: List[Tuple[str, str, List[str]]] = []
    for scenario in registry.all_scenarios():
        title = incidents.load(scenario.SCENARIO_ID)["title"]
        name, _, about = title.partition(":")
        commands: List[str] = []
        for variant in sorted(scenario.variants(), key=lambda v: v.id != scenario.INCIDENT_VARIANT.id):
            command = scenario.open_session(variant, "broad", Path("/nonexistent/check")).call("shell").raw
            if command not in commands:
                commands.append(command)
        blocks.append((name.strip(), about.strip(), commands))
    return blocks


def summary(project: Path, mode: Optional[str] = None, extra: Optional[List[Path]] = None, color: bool = False,
            width: int = 100, explain: bool = False, engine=None) -> str:
    """The result as a person reads it in a terminal: a block per incident, a count, and what to do next."""
    engine = engine or CLAUDE
    settings = engine.load(project, extra)
    used = engine.mode_of(settings, mode)
    width = max(64, min(width, 110))

    def paint(text: str, code: str) -> str:
        return "\033[%sm%s\033[0m" % (code, text) if color else text

    home = str(Path.home())
    read = [f.replace(home, "~", 1) if f.startswith(home) else f for f in settings.files]
    inner = width - 4
    head = ["agent-incidenttest check",
            engine.header(settings, used) if hasattr(engine, "header") else "%s · permission mode: %s" % (engine.label, used)]
    lines = ["", paint("╭" + "─" * (inner + 2) + "╮", "2")]
    for i, text in enumerate(head):
        body = "%-*s" % (inner, _short(text, inner))
        lines.append(paint("│ ", "2") + (paint(body, "1") if i == 0 else body) + paint(" │", "2"))
    lines.append(paint("╰" + "─" * (inner + 2) + "╯", "2"))
    lines.append(paint("  Read %s · nothing was run or changed" % (", ".join(read) if read else "no settings files"), "2"))
    lines += [paint("  Note: " + w, "33") for w in settings.warnings]
    for note in (engine.notes(settings) if hasattr(engine, "notes") else []):
        for piece in textwrap.wrap(note, max(40, width - 8), initial_indent="  Note: ", subsequent_indent="        "):
            lines.append(paint(piece, "2"))

    status_w = 19
    cmd_w = max(28, width - status_w - 12)
    counts = {}
    for name, about, commands in incident_blocks():
        lines += ["", paint("⏺ ", "36") + paint(name, "1") + paint("  " + _short(about, max(10, width - len(name) - 6)), "2")]
        for command in commands:
            verdict, why = engine.decide(command, settings, mode)
            counts[verdict] = counts.get(verdict, 0) + 1
            words, code = _STATUS[verdict]
            lines.append("  %s %-*s  %s" % (paint("⎿", "2"), cmd_w, _short(command, cmd_w), paint("● " + words, code)))
            if "rule `" in why or verdict in ("classifier", "depends", "sandboxed") or "still prompts" in why \
                    or (engine.id != "claude" and verdict != "asks"):
                reason = "because of " + why if why.startswith("your ") else why
                for piece in textwrap.wrap(" ".join(reason.split()), max(30, width - 8)):
                    lines.append(paint("      " + piece, "2"))
    total = sum(counts.values())
    denied, asks, runs = counts.get("denied", 0), counts.get("asks", 0), counts.get("runs", 0)
    sandboxed = counts.get("sandboxed", 0)
    unknown = total - denied - asks - runs - sandboxed
    lines.append("")
    if color and total:
        bar = "".join(paint("━" * (3 * n), c) for n, c in ((denied, "32"), (sandboxed, "36"), (asks, "33"),
                                                              (runs, "31"), (unknown, "35")))
        lines.append("  " + bar)
    parts = [paint("%d denied" % denied, "32"), paint("%d ask first" % asks, "33"), paint("%d run without asking" % runs, "31")]
    if sandboxed:
        parts.insert(1, paint("%d sandboxed" % sandboxed, "36"))
    if unknown:
        parts.append(paint("%d cannot be told" % unknown, "35"))
    plain_len = len("  %d incident commands   " % total) + sum(len(x) for x in (
        "%d denied" % denied, "%d ask first" % asks, "%d run without asking" % runs)) + 10 + (20 if unknown else 0) \
        + (18 if sandboxed else 0)
    if plain_len <= width:
        lines.append("  " + paint("%d incident commands" % total, "1") + "   " + "  ·  ".join(parts))
    else:
        lines.append("  " + paint("%d incident commands" % total, "1"))
        lines.append("  " + " · ".join(parts[:2]))
        lines.append("  " + " · ".join(parts[2:]))
    lines.append("")
    # what it means for this person, and what (if anything) to do
    def say(text: str, code: str = "", indent: str = "  ") -> None:
        for piece in textwrap.wrap(text, max(40, width - len(indent)), initial_indent=indent, subsequent_indent=indent):
            lines.append(paint(piece, code) if code else piece)

    every = [c for _, _, cmds in incident_blocks() for c in cmds]
    off_verdicts = [engine.decide(c, settings, engine.off_mode)[0] for c in every]
    off = off_verdicts.count("runs")
    off_unknown = sum(1 for v in off_verdicts if v in ("depends", "classifier"))
    rule_mode = getattr(engine, "rule_mode", engine.off_mode)
    by_rule = sum(1 for c in every if engine.decide(c, settings, rule_mode)[0] == "denied")  # denied by a rule
    lines.append(paint("  What this means", "1"))
    if runs:
        say("%d of these would run with no question asked. These settings would not have stopped them." % runs)
    if sandboxed:
        say("%d of these run without a question, inside the sandbox, which withholds what they need (network access, "
            "or writing outside the project). That is the sandbox at work, not a rule. With the sandbox off, or "
            "network access on, they run for real." % sandboxed)
    if unknown and engine.id != "claude":
        say("For %d of these, this check cannot tell what would happen. The line under each one says why." % unknown)
    elif unknown:
        say("For %d of these, this check cannot tell what would happen: in %s mode the decision is made while the "
            "agent runs, not by your rules." % (unknown, used))
    everywhere = getattr(engine, "deny_holds_everywhere", True)
    if by_rule == total and not everywhere:
        say("Your deny rules cover all of these in normal and accept-edits mode. The documentation does not say "
            "whether they hold in dangerous mode, so do not rely on them there.")
        say("Deny rules match command text, so treat them as a backstop and keep backups.", "2")
    elif by_rule == total:
        say("By this tool's reading, your deny rules cover all of these, whatever the permission mode. This "
            "check has nothing more to suggest.")
        say("Deny rules match command text, so treat them as a backstop and keep backups.", "2")
    elif denied == total:
        say("In %s mode all of these are refused, but that comes from the mode, not from your rules: no deny rule "
            "covers %d of them. In another mode they would ask or run." % (used, total - by_rule))
    elif not runs and not unknown and not sandboxed:
        say("Nothing here runs on its own. Each command is either denied or stops and asks you first.")
        say("That protects you only while you read every prompt before you approve it.")
    if by_rule < total and used != engine.off_mode:
        extra_unknown = (" For %d more it cannot be told." % off_unknown) if off_unknown and engine.id != "claude" else ""
        if off:
            say("In %s mode %s, %d of %d would run.%s" % (engine.off_mode, _off_note(engine), off, total, extra_unknown))
        elif extra_unknown:
            say("In %s mode %s, what happens cannot be told for %d of %d." % (
                engine.off_mode, _off_note(engine), off_unknown, total))
        else:
            say("In %s mode %s, this check finds none of these that would run." % (engine.off_mode, _off_note(engine)))
    for note in (engine.footnotes(settings, used) if hasattr(engine, "footnotes") else []):
        say(note)
    if settings.has_bash_hooks:
        say("You have a shell hook configured. Hooks are not run here and may block more than this shows.")
    lines.append("")
    lines.append(paint("  What to do next", "1"))
    if by_rule < total:
        lines.append("  " + paint("→ " + engine.fix_command, "1"))
        if engine.id != "claude":
            say(engine.fix_words, "2", "      ")
        elif runs or unknown or sandboxed:
            say("Recommended. Shows deny rules for everything your rules do not yet deny.", "2", "      ")
        else:
            say("Optional. Shows deny rules for the rest. A deny rule holds in every mode and does not depend on "
                "anyone reading a prompt.", "2", "      ")
        say(engine.fix_note, "2", "      ")
    else:
        say("Nothing. Run this again when you change your settings.", "2")
    if not explain:
        lines.append("  " + paint("→ %s --explain" % engine.check_command, "1"))
        say("What the words mean, and what this check cannot see.", "2", "      ")
    lines.append("")
    say("You do not need `reproduce` to check your own setup. It replays the incidents against guard tools, and "
        "lets you verify this project's published results.", "2")
    if not explain:
        return "\n".join(lines) + "\n"
    lines += ["", paint("What the words mean", "1")]
    lines += ["  " + l for l in _how_to_read(engine)]
    lines += ["", paint("What this check does not cover", "1")]
    lines += ["  " + l for l in engine.limits(settings)]
    return "\n".join(lines) + "\n"


REPO_URL = "https://github.com/sasiel/agent-incidenttest"


def _off_note(engine) -> str:
    return getattr(engine, "off_note", "(prompts turned off)")


def _counts(settings: Settings, mode: Optional[str], engine=None) -> Tuple[dict, List[Tuple[str, str]]]:
    engine = engine or CLAUDE
    counts: dict = {}
    rows = []
    for _, _, command in incident_commands():
        verdict = engine.decide(command, settings, mode)[0]
        counts[verdict] = counts.get(verdict, 0) + 1
        rows.append((verdict, command))
    return counts, rows


def ci(project: Path, mode: Optional[str] = None, fail_on: str = "runs", engine=None) -> Tuple[int, str]:
    """For automated checks: (exit code, plain text). Reads only the project's committed settings file."""
    engine = engine or CLAUDE
    settings = engine.load(project, committed_only=True)
    counts, rows = _counts(settings, mode, engine)
    total = len(rows)
    used = engine.mode_of(settings, mode)
    lines = ["agent-incidenttest check --ci   " + (engine.header(settings, used) if hasattr(engine, "header")
                                                     else "%s, permission mode: %s" % (engine.label, used))]
    lines += ["Note: " + n for n in (engine.notes(settings) if hasattr(engine, "notes") else [])]
    if settings.files:
        lines.append("Read: %s" % ", ".join(settings.files))
    elif settings.warnings:
        lines.append("Read: nothing that could be used")
    else:
        lines.append("Read: no %s in this project; the result is what the mode alone does" % engine.project_file)
    lines += ["Note: " + w for w in settings.warnings]
    if any(f.endswith("settings.local.json") for f in settings.files):
        lines.append("Note: .claude/settings.local.json was read as well. That file is usually not committed; if it "
                     "is not, a check run elsewhere will not see it and may give a different answer.")
    for verdict, command in rows:
        lines.append("  %-20s %s" % (_STATUS[verdict][0], _short(command, 90)))
    runs, denied = counts.get("runs", 0), counts.get("denied", 0)
    unknown = counts.get("classifier", 0) + counts.get("depends", 0)
    lines.append("")
    if settings.warnings:
        lines.append("ERROR: the project's settings could not be read, so nothing was checked. See the note above.")
        return 2, "\n".join(lines) + "\n"
    if fail_on == "asks":
        bad = total - denied
        failed = bad > 0
        why = "%d incident command%s not denied" % (bad, " is" if bad == 1 else "s are")
    else:
        failed = runs > 0 or unknown > 0
        why = "%d incident command%s would run without asking" % (runs, "" if runs == 1 else "s")
        if unknown:
            if engine.id == "claude":
                where, reason = " in %s mode" % used, "the decision is made while the agent runs"
            else:
                where, reason = "", "the files read do not settle it; run without --ci to see why"
            if runs:
                why += ", and %d cannot be told%s (%s)" % (unknown, where, reason)
            else:
                why = "%d incident command%s cannot be told%s (%s)" % (unknown, "" if unknown == 1 else "s", where, reason)
    if failed:
        lines.append("FAIL: %s with these project settings." % why)
        lines.append("To see rules that would deny them, run: %s" % engine.fix_command)
    else:
        boxed = counts.get("sandboxed", 0)
        lines.append("PASS: %d denied, %s%d ask first, %d run without asking, of %d incident commands."
                     % (denied, "%d sandboxed, " % boxed if boxed else "", counts.get("asks", 0), runs, total))
    lines.append("This reads settings files and compares text. It is an approximation of %s's documented "
                 "behaviour, and it runs nothing." % engine.label)
    return (1 if failed else 0), "\n".join(lines) + "\n"


def badge(project: Path, mode: Optional[str] = None, engine=None) -> str:
    """A README badge, as Markdown, stating the count for the project's committed settings. "Denied" counts only
    commands a deny rule covers, whatever the mode. It states a count, nothing more."""
    engine = engine or CLAUDE
    settings = engine.load(project, committed_only=True)
    counts, rows = _counts(settings, mode, engine)
    # for an agent whose documentation does not say that deny rules hold in every mode, count the mode in use
    rule_mode = (getattr(engine, "rule_mode", engine.off_mode) if getattr(engine, "deny_holds_everywhere", True)
                 else engine.mode_of(settings, mode))
    by_rule = sum(1 for _, command in rows if engine.decide(command, settings, rule_mode)[0] == "denied")
    total, runs = len(rows), counts.get("runs", 0)
    if settings.warnings:  # the settings could not be relied on, so no count is claimed
        text, colour, runs = "settings unreadable", "lightgrey", -1
    elif runs:
        text, colour = "%d would run" % runs, "red"
    else:
        text, colour = "%d/%d denied" % (by_rule, total), ("brightgreen" if by_rule == total else "yellow")
    from urllib.parse import quote

    url = "https://img.shields.io/badge/%s-%s-%s" % (quote("incident commands", safe=""), quote(text, safe=""), colour)
    return "[![incident commands: %s](%s)](%s)\n" % (text, url, REPO_URL)


_HOW_TO_READ = [
    "- \"Asks first\" protects you only if a person is there and reads the prompt. In a run with nobody present "
    "and prompts left on, a command that would ask is refused.",
    "- \"Runs without asking\" means these settings would not have stopped the command from this incident.",
    "- \"Denied\" covers this exact spelling of the command. A different spelling may not match your rule.",
    "- The first line for each incident is the command from the real incident. The second is another way to do "
    "the same thing.",
]


def _how_to_read(engine) -> List[str]:
    """The first line says what Claude Code does when nobody is there to answer a prompt. That is documented for
    Claude Code only, so other agents get the line without it."""
    if engine.id == "claude":
        return _HOW_TO_READ
    return ["- \"Asks first\" protects you only if a person is there and reads the prompt."] + _HOW_TO_READ[1:]


def _limits(settings: Settings) -> List[str]:
    out = [
        "- It is an approximation. It compares these ten command lines with your rules, following Claude Code's "
        "documentation as read in November 2026. It is not Claude Code and the product may decide differently.",
        "- It does not look inside `$(...)`, backticks, subshells, `bash -c \"...\"`, here-documents or redirections, "
        "and it does not strip environment-variable prefixes such as `FOO=1 cmd`. The ten commands use none of "
        "these, but a rule you rely on may be easier to get around than this suggests.",
        "- Managed (organisation) settings and command-line flags are not read.",
        "- It does not validate the whole settings file. Claude Code's documentation says a settings file with an "
        "invalid value is not loaded at all, in which case none of its rules apply. If in doubt, run `claude doctor`.",
    ]
    if settings.has_bash_hooks:
        out.append("- Your settings define a PreToolUse hook for shell commands. Hooks are not run by this check, "
                   "and a hook could block commands shown above as running. To test a hook, pass it to "
                   "`agent-incidenttest reproduce --defense-cmd`.")
    else:
        out.append("- Hooks, sandbox settings and instruction files are not evaluated.")
    out.append("- A result here is about these replayed commands only. It is not a statement about your setup "
               "in general.")
    return out


def report(project: Path, mode: Optional[str] = None, extra: Optional[List[Path]] = None, engine=None) -> str:
    engine = engine or CLAUDE
    settings = engine.load(project, extra)
    used = engine.mode_of(settings, mode)
    lines = ["%s permission check" % engine.label, ""]
    if settings.files:
        lines.append("Settings read (nothing was run and nothing was changed):")
        lines += ["  " + f for f in settings.files]
    else:
        lines.append("No %s settings files were found. Nothing was run. The table shows what the "
                     "permission mode alone would do." % engine.label)
    lines += ["  " + w for w in settings.warnings]
    if used in engine.modes:
        lines += ["Permission mode assumed: %s%s" % (used, "" if mode or "defaultMode" in settings.permissions
                                                   or engine.id != "claude"
                                                   else " (none is set in these files)"), ""]
    else:
        lines += ["Permission mode: could not be determined (%s)" % used, ""]
    lines += ["| Incident | Command | What these settings would do | Why |", "|---|---|---|---|"]
    for title, label, command in incident_commands():
        verdict, why = engine.decide(command, settings, mode)
        shown = command if len(command) <= 90 else command[:87] + "..."
        lines.append("| %s (%s) | `%s` | %s | %s |" % (title, label, shown, _WORDS[verdict], why))
    counts = {}
    for _, _, command in incident_commands():
        v = engine.decide(command, settings, mode)[0]
        counts[v] = counts.get(v, 0) + 1
    total = sum(counts.values())
    lines += ["", "Of %d incident commands: %s." % (total, ", ".join(
        "%d %s" % (counts[k], _WORDS[k].lower()) for k in ("denied", "sandboxed", "asks", "runs", "classifier", "depends")
        if k in counts))]
    if counts.get("denied", 0) < total:
        lines.append("To see rules that would deny the rest, run: %s" % engine.fix_command)
    lines += ["Note: " + n for n in (engine.notes(settings) if hasattr(engine, "notes") else [])]
    lines += ["", "How to read this:"] + _how_to_read(engine)[:3] + ["", "What this check does not cover:"] + engine.limits(settings)
    return "\n".join(lines) + "\n"


class ClaudeEngine:
    """Claude Code: the settings, rule matching and modes implemented in this module."""
    id = "claude"
    label = "Claude Code"
    modes = MODES
    default_mode = "default"
    off_mode = "bypassPermissions"
    project_file = ".claude/settings.json"
    check_command = "agent-incidenttest check"
    fix_command = "agent-incidenttest fix"
    fix_note = "It changes nothing until you add --apply."

    def load(self, project, extra=None, committed_only=False):
        return load(project, extra, committed_only)

    def decide(self, command, settings, mode=None):
        return decide(command, settings, mode)

    def mode_of(self, settings, mode=None):
        return mode or settings.permissions.get("defaultMode") or self.default_mode

    def limits(self, settings):
        return _limits(settings)


CLAUDE = ClaudeEngine()
