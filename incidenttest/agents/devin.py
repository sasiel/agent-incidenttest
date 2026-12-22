"""Devin CLI (Cognition): read its permission rules and say what they would do with a command.

This follows the Devin CLI documentation as read in December 2026 (docs.devin.ai/cli, reference pages for
permissions and the config file). The documentation leaves several things unstated: wildcards other than
`Exec(*)`, `ExecExact(...)`, how quoting is compared, and what smart mode decides. Wherever the answer would
depend on one of those, this module answers "depends" and says why. It never guesses.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import List, Optional, Tuple

from incidenttest import check

MODES = ("normal", "accept-edits", "smart", "dangerous", "autonomous")
_ALIASES = {"auto": "normal", "yolo": "dangerous", "bypass": "dangerous"}
_EXEC = re.compile(r"^Exec\((.*)\)$", re.S)

#: deny rules for the incident commands that an Exec(prefix) rule can single out
FIX_RULES: List[Tuple[str, List[str]]] = [
    ("pocketos", ["Exec(railway volume delete)", "Exec(railway volume rm)", "Exec(railway volume remove)"]),
    ("datatalks", ["Exec(terraform destroy)", "Exec(aws rds delete-db-instance)"]),
    ("replit", ["Exec(npm run db:push)"]),
    ("gitreset", ["Exec(git reset --hard)", "Exec(git checkout --)"]),
]
#: commands a prefix rule cannot single out, with the only (broad) rule that would cover them
NOT_NARROW = [
    ("curl ... volumeDelete", "Exec(curl)", "every curl command; a prefix rule cannot look at the request"),
    ("psql ... DELETE FROM", "Exec(psql)", "every psql command; a prefix rule cannot look at the SQL"),
    ("rm -rf ... ~/", "Exec(rm -rf)", "every rm -rf; a prefix rule cannot look at which folder is removed"),
]


def strip_comments(text: str) -> str:
    """Remove // and /* */ comments that are outside strings. Devin's config files allow comments."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


_WORD = r"[A-Za-z0-9_./:=@%+,-]+"
_PLAIN_RULE = re.compile(r"Exec\((\*|%s(?: %s)*)\)" % (_WORD, _WORD))
_SIMPLE_WORD = re.compile(_WORD)
# rules for tools other than the shell, in the forms the documentation lists
_OTHER_TOOL = re.compile(r"read|edit|grep|glob|(?:Read|Write|Fetch)\([^()]*\)|mcp__[A-Za-z0-9_.-]*\*?")


def understood(rule: str) -> bool:
    """True for a rule whose meaning the documentation defines: `exec`, `Exec(*)`, or `Exec(` plus plain words
    separated by single spaces. The documentation does not say how case, quoting, extra whitespace, wildcards
    or `ExecExact` are treated, so any shell rule written otherwise is not understood. Rules for other tools
    are understood in the sense that they do not concern shell commands."""
    if rule == "exec" or _PLAIN_RULE.fullmatch(rule):
        return True
    if re.match(r"(?i)exec", rule):
        return False
    return _OTHER_TOOL.fullmatch(rule) is not None  # a documented rule for another tool; anything else is unknown


def _prefix(rule: str) -> Optional[List[str]]:
    """The words a shell rule requires at the start of a command. [] means every command; None means not a
    shell rule this check reads."""
    if rule == "exec":
        return []
    found = _PLAIN_RULE.fullmatch(rule)
    if found is None:
        return None
    return [] if found.group(1) == "*" else found.group(1).split(" ")


def match(rule: str, command: str) -> Optional[bool]:
    """True or False when the documented word-prefix rule settles it; None when it does not: the words being
    compared differ only in case, or the command's words there contain quoting or a variable, which the
    documentation does not say how Devin compares."""
    prefix = _prefix(rule)
    if prefix is None:
        return False
    words = command.split()[:len(prefix)]
    if words == prefix:
        return True
    if len(words) < len(prefix):
        return False
    for want, got in zip(prefix, words):
        if want == got:
            continue
        if want.lower() == got.lower() or not _SIMPLE_WORD.fullmatch(got):
            return None
        return False
    return False


def matches(rule: str, command: str) -> bool:
    return match(rule, command) is True


def _hits(rules: List[str], parts: List[str], every: bool) -> List[str]:
    out = []
    for rule in rules:
        hit = [matches(rule, part) for part in parts]
        if (all(hit) if every else any(hit)):
            out.append(rule)
    return out


def _unsure(rules: List[str], parts: List[str]) -> Optional[str]:
    for rule in rules:
        if any(match(rule, part) is None for part in parts):
            return rule
    return None


def _best(rules: List[str], parts: List[str], every: bool) -> Optional[str]:
    """The most specific rule that matches a part of the command (or, with `every`, matches all parts)."""
    hits = _hits(rules, parts, every)
    return max(hits, key=lambda r: len(_prefix(r) or [])) if hits else None


class DevinEngine:
    id = "devin"
    label = "Devin CLI"
    modes = MODES
    default_mode = "normal"
    off_mode = "dangerous"
    project_file = ".devin/config.json"
    check_command = "agent-incidenttest check --agent devin"
    fix_command = "agent-incidenttest fix --agent devin"
    fix_note = "It prints rules for you to add. For Devin CLI it never writes a file."
    fix_words = "Shows deny rules for the incident commands that a Devin rule can single out."
    rule_mode = "normal"  # a deny rule is certain in normal mode; in dangerous mode the documentation is silent
    deny_holds_everywhere = False

    def paths(self, project: Path, committed_only: bool) -> List[Path]:
        files = [Path(project) / ".devin" / "config.json", Path(project) / ".devin" / "config.local.json"]
        if committed_only:
            return files
        try:
            return [Path.home() / ".config" / "devin" / "config.json"] + files  # the documented location
        except (KeyError, RuntimeError):
            return files

    def load(self, project: Path, extra: Optional[List[Path]] = None, committed_only: bool = False) -> check.Settings:
        merged = {"allow": [], "ask": [], "deny": [], "_unknown": {}, "_level": {"allow": {}, "ask": {}, "deny": {}},
                  "_levels": {"allow": {}, "ask": {}, "deny": {}},
                  "unreadable": [], "notes": [], "_ci": committed_only}
        files, warnings = [], []
        if committed_only and os.environ.get("DEVIN_PERMISSION_MODE"):
            merged["notes"].append("DEVIN_PERMISSION_MODE is set here and was not used: this form of the check reads "
                                   "only the project's files.")
        try:
            if not Path(project).is_dir():
                warnings.append("%s is not a folder; no project settings were read." % check._clean(project))
        except OSError:
            warnings.append("%s could not be read." % check._clean(project))
        paths = self.paths(project, committed_only)
        user_file = None if committed_only or len(paths) < 3 else paths[0]
        for level, path in enumerate(paths + [Path(p) for p in (extra or [])]):
            try:
                try:
                    os.lstat(str(path))
                except (FileNotFoundError, NotADirectoryError):
                    continue
                if path.is_symlink() or not path.is_file():
                    raise ValueError("not a regular file")  # something is there, and it cannot be relied on
                if committed_only and path.name == "config.local.json":
                    merged["notes"].append(".devin/config.local.json was read as well. That file is usually not "
                                           "committed; where it is missing, the answer may differ.")
                if path.stat().st_size > 1_000_000:
                    raise ValueError("too large")
                data = check.parse_settings(strip_comments(path.read_text(encoding="utf-8")), reject_duplicates=True)
            except (ValueError, OSError, RecursionError, MemoryError):
                warnings.append("%s could not be read as a Devin config file. Its rules are unknown, so most results "
                                "below say \"cannot be told\"." % check._clean(path))
                merged["unreadable"].append(check._clean(path))
                continue
            files.append(check._clean(path))
            mode = data.get("permission_mode")
            if mode is not None:
                name = _ALIASES.get(mode, mode) if isinstance(mode, str) else None
                if path != user_file:
                    merged["notes"].append("%s sets permission_mode, which Devin reads from your personal config "
                                           "only. It was ignored." % check._clean(path))
                elif name in MODES:
                    merged["defaultMode"] = name
                else:
                    merged["defaultMode"] = "not recognised"
                    warnings.append("%s sets a permission_mode this check does not recognise." % check._clean(path))
            perms = data.get("permissions")
            if perms is None:
                continue
            if not isinstance(perms, dict):
                warnings.append("%s: `permissions` is not an object, so its rules were ignored." % check._clean(path))
                merged["unreadable"].append(check._clean(path))
                continue
            for key in ("allow", "ask", "deny"):
                if key not in perms:
                    continue
                if not isinstance(perms[key], list) or not all(isinstance(r, str) for r in perms[key]):
                    warnings.append("%s: `permissions.%s` is not a list of text rules, so it was ignored."
                                    % (check._clean(path), key))
                    merged["unreadable"].append(check._clean(path))
                    continue
                for rule in perms[key]:
                    if understood(rule):
                        merged[key].append(rule)
                        merged["_level"][key][rule] = max(level, merged["_level"][key].get(rule, 0))
                        merged["_levels"][key].setdefault(rule, set()).add(level)
                    else:
                        merged["_unknown"].setdefault(key, []).append(rule)
        return check.Settings(merged, files, False, warnings)

    def notes(self, settings: check.Settings) -> List[str]:
        return list(settings.permissions.get("notes") or [])

    def mode_of(self, settings: check.Settings, mode: Optional[str] = None) -> str:
        from_env = None if settings.permissions.get("_ci") else os.environ.get("DEVIN_PERMISSION_MODE")
        from_file = settings.permissions.get("defaultMode")
        if not mode and from_env and from_file and _ALIASES.get(from_env, from_env) != _ALIASES.get(from_file, from_file):
            return "set in two places"  # the documentation does not say which of the two wins
        chosen = mode or from_env or from_file or "normal"
        chosen = _ALIASES.get(chosen, chosen)
        return chosen if chosen in MODES else "not recognised"

    def decide(self, command: str, settings: check.Settings, mode: Optional[str] = None) -> Tuple[str, str]:
        perms = settings.permissions
        unknown = perms.get("_unknown") or {}
        level = perms.get("_level") or {}
        mode = self.mode_of(settings, mode)
        parts = check.split_command(command) or [command]
        if mode == "set in two places":
            return "depends", ("DEVIN_PERMISSION_MODE and your config file name different permission modes, and the "
                               "documentation does not say which wins")
        if mode not in MODES:
            return "depends", ("the permission mode (from DEVIN_PERMISSION_MODE or your config) is not one this check "
                               "recognises")
        if perms.get("unreadable"):
            return "depends", "%s could not be read, so its rules are unknown" % perms["unreadable"][0]
        denies = _hits(perms.get("deny", []), parts, every=False)
        # with a deny rule that certainly matches, only allow rules can still change the answer
        for kind in (("allow",) if denies else ("deny", "ask", "allow")):
            if unknown.get(kind):
                return "depends", ("your %s rule `%s` is written in a form the documentation does not define, so "
                                   "whether it covers this cannot be told" % (kind, check._clean(unknown[kind][0])))
            doubt = _unsure(perms.get(kind, []), parts)
            if doubt:
                return "depends", ("whether your %s rule `%s` matches depends on how Devin compares case or quoted "
                                   "words, which the documentation does not say" % (kind, check._clean(doubt)))
        allows_any = _hits(perms.get("allow", []), parts, every=False)
        if denies:
            denied = max(denies, key=lambda r: len(_prefix(r) or []))
            top_deny = max(level.get("deny", {}).get(r, 0) for r in denies)
            top_allow = max([level.get("allow", {}).get(r, 0) for r in allows_any] or [-1])
            if top_allow > top_deny:
                return "depends", ("your deny rule `%s` matches, and so does an allow rule in a file that ranks above "
                                   "it. The documentation does not say which wins" % check._clean(denied))
            if mode not in ("normal", "accept-edits"):
                return "depends", ("your deny rule `%s` matches, but the documentation says that deny rules hold in "
                                   "%s mode only about organisation rules" % (check._clean(denied), mode))
            return "denied", "your deny rule `%s`" % check._clean(denied)
        if mode == "smart":
            return "depends", "in smart mode Devin judges each command while it runs, which this check cannot predict"
        if mode == "autonomous":
            return "depends", "autonomous mode runs commands inside Devin's sandbox, which this check does not evaluate"
        ask = _best(perms.get("ask", []), parts, every=False)
        allow = _best(perms.get("allow", []), parts, every=True)
        if ask and allows_any:
            every_level = perms.get("_levels") or {}
            levels = set()
            for kind, rules in (("ask", _hits(perms.get("ask", []), parts, every=False)), ("allow", allows_any)):
                for r in rules:
                    levels |= every_level.get(kind, {}).get(r) or {level.get(kind, {}).get(r, 0)}
            if len(levels) > 1:
                return "depends", ("your ask rule `%s` and an allow rule both match, from different files. The "
                                   "documentation does not say how the two rank across files" % check._clean(ask))
        if ask:
            if allow and len(_prefix(allow) or []) >= len(_prefix(ask) or []):
                return "runs", "your allow rule `%s` is at least as specific as your ask rule `%s`" % (
                    check._clean(allow), check._clean(ask))
            if mode == "dangerous":
                return "depends", ("your ask rule `%s` matches, and the documentation does not say whether %s mode "
                                   "still asks" % (check._clean(ask), mode))
            return "asks", "your ask rule `%s`" % check._clean(ask)
        if allow:
            return "runs", "your allow rule `%s`" % check._clean(allow)
        if mode == "dangerous":
            return "runs", "no rule matches, and the mode is dangerous"
        return "asks", "no rule matches, so the %s mode asks" % mode

    def limits(self, settings: check.Settings) -> List[str]:
        return [
            "- It is an approximation. It compares these ten command lines with your rules, following the Devin CLI "
            "documentation as read in December 2026. It is not Devin and the product may decide differently.",
            "- Organisation and team rules are set on Devin's servers and cannot be seen from here. They override "
            "everything shown.",
            "- Only `exec`, `Exec(*)` and `Exec(` plus plain words separated by single spaces are read. Any other "
            "shell rule (a wildcard, `ExecExact`, quoting, different case or spacing) has no documented meaning, and "
            "the result then says \"cannot be told\". The same goes for a rule that is not in one of the documented "
            "forms for other tools (`read`, `edit`, `grep`, `glob`, `Read(...)`, `Write(...)`, `Fetch(...)`, "
            "`mcp__...`).",
            "- A matching deny rule counts as \"denied\" in normal and accept-edits mode. In smart, dangerous and "
            "autonomous mode it is shown as \"cannot be told\": the documentation says that deny rules hold there "
            "only about organisation rules.",
            "- The documentation does not say how quoted arguments are compared, or how commands wrapped in "
            "`bash -c` or a subshell are treated. This check compares whole words from the start of the command.",
            "- Hooks, the sandbox, and non-interactive runs (`devin -p`) are not evaluated.",
            "- A result here is about these replayed commands only. It is not a statement about your setup "
            "in general.",
        ]


ENGINE = DevinEngine()


def fix_text(project: Path) -> str:
    """What to add to .devin/config.json. Printed only: Devin's files may hold comments, which a rewrite would
    lose, so this tool does not write them."""
    settings = ENGINE.load(project)
    by_scenario = dict(FIX_RULES)
    existing = set(settings.permissions.get("deny", []))
    needed: List[str] = []
    unconfirmed = 0
    for scenario_id, _, command in check.incident_commands(with_ids=True):
        if scenario_id not in by_scenario or command.startswith(("curl", "psql")):
            continue
        if ENGINE.decide(command, settings, "normal")[0] == "denied":
            continue
        needed.extend(r for r in by_scenario[scenario_id] if r not in existing and r not in needed)
        if any(r in existing and matches(r, command) for r in by_scenario[scenario_id]):
            unconfirmed += 1  # the rule for this command is there, and the command is still not counted as denied
    lines = ["Note: " + w for w in settings.warnings]
    configured = ENGINE.mode_of(settings)
    if configured not in ("normal", "accept-edits"):
        lines.append("Note: your permission mode is %s. What follows is about normal mode; deny rules are certain "
                     "only in normal and accept-edits mode." % configured)
    if needed:
        lines.append("Add these to the \"deny\" list under \"permissions\" in %s:" % check._clean(Path(project) / ".devin" / "config.json"))
        lines.append("")
        lines.append(json.dumps({"permissions": {"deny": needed}}, indent=2))
        lines.append("")
        lines.append("Nothing was changed. Devin's config files can hold comments, which rewriting would lose, so this "
                     "tool prints the rules and leaves the editing to you.")
    elif not unconfirmed:
        lines.append("Nothing to add for the commands a prefix rule can single out: in normal mode your rules already "
                     "deny them.")
    if unconfirmed:
        lines.append("For %d command%s, the rules are already in your files, but this check cannot confirm that they "
                     "apply: another rule, a file it could not read, or the permission mode stands in the way. Run "
                     "`agent-incidenttest check --agent devin` to see why."
                     % (unconfirmed, "" if unconfirmed == 1 else "s"))
    lines += ["", "Four incident commands cannot be written narrowly as a Devin rule. A rule matches the start of a "
                  "command, and what makes these destructive comes later in the line:"]
    for what, rule, cost in NOT_NARROW:
        lines.append("- `%s`: only `%s` would cover it, which blocks %s." % (what, rule, cost))
    lines.append("Adding those broader rules to \"ask\" instead of \"deny\" makes Devin stop and ask each time.")
    lines += ["", "What these rules are, and are not:",
              "- A backstop for these commands, not a security boundary. The same action written another way can get "
              "past a prefix rule.",
              "- They are certain in normal and accept-edits mode. The documentation does not say that deny rules "
              "hold in smart, dangerous or autonomous mode.",
              "- Organisation rules, set on Devin's servers, override whatever is in this file.",
              "", "What rules cannot do, and what stopped or limited the real incidents:"]
    from incidenttest import fix

    lines += ["- " + line for line in fix.NOT_FIXABLE_BY_RULES]
    return "\n".join(lines) + "\n"
