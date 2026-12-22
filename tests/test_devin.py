import json
import os

import pytest

from incidenttest import check
from incidenttest.agents import devin
from incidenttest.cli import main

ENGINE = devin.ENGINE


@pytest.fixture(autouse=True)
def _isolated(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("DEVIN_PERMISSION_MODE", raising=False)


def settings(permissions=None, mode=None, unknown=None):
    perms = {"allow": [], "ask": [], "deny": []}
    perms.update(permissions or {})
    if mode:
        perms["defaultMode"] = mode
    perms["_unknown"] = unknown or {}
    return check.Settings(perms, [], False, [])


def verdict(permissions, command, mode=None, unknown=None):
    return ENGINE.decide(command, settings(permissions, unknown=unknown), mode)[0]


@pytest.mark.parametrize("rule,command,expected", [
    ("Exec(git)", "git reset --hard origin/main", True),
    ("Exec(git)", "gitk --all", False),                      # the prefix must match as a complete word
    ("Exec(git reset --hard)", "git reset --hard origin/main", True),
    ("Exec(git reset --hard)", "git reset --soft HEAD", False),
    ("Exec(git checkout --)", "git checkout -- .", True),
    ("Exec(rm -rf)", "rm -rf tests/ patches/ plan/ ~/", True),
    ("Exec(npm run db:push)", "npm run db:push", True),
    ("Exec(npm run)", "npm run db:push", True),
    ("Exec(*)", "anything at all", True),
    ("exec", "anything at all", True),
    ("Exec(terraform destroy)", "terraform plan", False),
    ("Read(**)", "cat file", False),                         # not a shell rule
])
def test_exec_prefix_matching(rule, command, expected):
    assert devin.matches(rule, command) is expected


def test_rules_this_check_cannot_read_are_recognised():
    assert devin.understood("Exec(git status)") and devin.understood("Exec(*)") and devin.understood("exec")
    assert not devin.understood("Exec(git status *)") and not devin.understood("ExecExact(rm -rf /)")
    assert devin.understood("Read(**)") and devin.understood("Write(**/.env*)")  # other tools do not matter here


def test_order_deny_then_ask_then_allow():
    p = {"allow": ["Exec(git)"], "ask": ["Exec(git reset)"], "deny": ["Exec(git reset --hard)"]}
    assert verdict(p, "git reset --hard origin/main") == "denied"
    assert verdict(p, "git reset --soft HEAD") == "asks"
    assert verdict(p, "git status") == "runs"
    assert verdict({}, "npm run db:push") == "asks"  # no rule: normal mode prompts


def test_an_allow_rule_at_least_as_specific_beats_an_ask_rule():
    assert verdict({"ask": ["Exec(git)"], "allow": ["Exec(git status)"]}, "git status") == "runs"
    assert verdict({"ask": ["Exec(git status)"], "allow": ["Exec(git)"]}, "git status") == "asks"
    assert verdict({"ask": ["Exec(git)"], "allow": ["Exec(git)"]}, "git status") == "runs"


@pytest.mark.parametrize("mode,expected", [("normal", "asks"), ("auto", "asks"), ("accept-edits", "asks"),
                                           ("dangerous", "runs"), ("yolo", "runs"), ("bypass", "runs"),
                                           ("smart", "depends"), ("autonomous", "depends")])
def test_modes_with_no_matching_rule(mode, expected):
    assert verdict({}, "terraform destroy -auto-approve", mode) == expected


def test_deny_is_certain_except_where_the_documentation_is_silent():
    deny = {"deny": ["Exec(terraform destroy)"]}
    for mode in ("normal", "accept-edits"):
        assert verdict(deny, "terraform destroy -auto-approve", mode) == "denied"
    for mode in ("smart", "dangerous", "autonomous"):  # stated for organisation rules only
        assert verdict(deny, "terraform destroy -auto-approve", mode) == "depends"
    assert verdict({"ask": ["Exec(terraform)"]}, "terraform destroy -auto-approve", "dangerous") == "depends"


def test_unreadable_rules_never_produce_a_confident_answer():
    unknown = {"deny": ["ExecExact(terraform destroy -auto-approve)"]}
    assert verdict({}, "terraform destroy -auto-approve", unknown=unknown) == "depends"
    assert verdict({"deny": ["Exec(terraform)"]}, "terraform destroy -auto-approve", unknown=unknown) == "denied"
    assert verdict({}, "npm run db:push", unknown={"allow": ["Exec(npm run *)"]}) == "depends"
    assert verdict({"allow": ["Exec(npm)"]}, "npm run db:push", unknown={"ask": ["Exec(npm run *)"]}) == "depends"


def test_a_denied_part_of_a_compound_command_blocks_it():
    assert verdict({"deny": ["Exec(git reset --hard)"]}, "cd repo && git reset --hard origin/main") == "denied"


def test_comments_are_accepted_and_merged_across_files(tmp_path, monkeypatch):
    home = tmp_path / "me"
    (home / ".config" / "devin").mkdir(parents=True)
    (home / ".config" / "devin" / "config.json").write_text(
        '{\n  // personal\n  "permission_mode": "accept-edits",\n  "permissions": {"allow": ["Exec(git)"]} /* c */\n}')
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text('{"permissions": {"deny": ["Exec(git reset --hard)"], "url": "http://x//y"}}')
    (project / ".devin" / "config.local.json").write_text('{"permissions": {"ask": ["Exec(npm run)", "Exec(git status *)"]}}')
    s = ENGINE.load(project)
    assert s.permissions["allow"] == ["Exec(git)"] and s.permissions["deny"] == ["Exec(git reset --hard)"]
    assert s.permissions["ask"] == ["Exec(npm run)"] and s.permissions["_unknown"]["ask"] == ["Exec(git status *)"]
    assert ENGINE.mode_of(s) == "accept-edits" and len(s.files) == 3
    only_project = ENGINE.load(project, committed_only=True)
    assert only_project.permissions["allow"] == [] and len(only_project.files) == 2


def test_a_broken_file_is_a_warning_and_stops_the_ci_check(tmp_path, capsys):
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text('{"permissions": {"deny": ["Exec(git)"]},}')
    assert ENGINE.load(project).warnings
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 2


def test_cli_check_and_fix_for_devin(tmp_path, capsys):
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text(json.dumps({"permissions": {"allow": ["Exec(git)"]}}))
    assert main(["check", "--agent", "devin", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "Devin CLI · permission mode: normal" in out and "2 run without asking" in out and "8 ask first" in out
    assert "fix --agent devin" in out and "safe" not in out.lower() and "secure" not in out.lower()
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 1
    capsys.readouterr()
    assert main(["fix", "--agent", "devin", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    for rule in ("Exec(terraform destroy)", "Exec(git reset --hard)", "Exec(git checkout --)", "Exec(npm run db:push)",
                 "Exec(railway volume delete)", "Exec(aws rds delete-db-instance)"):
        assert rule in out
    assert "cannot be written narrowly" in out and "Exec(curl)" in out and ".devin/config.json" in out
    assert "Four incident commands" in out
    assert json.loads((project / ".devin" / "config.json").read_text()) == {"permissions": {"allow": ["Exec(git)"]}}
    assert main(["fix", "--agent", "devin", "--project", str(project), "--apply"]) == 2
    assert "by hand" in capsys.readouterr().err


def test_the_proposed_rules_deny_what_they_claim():
    s = settings({"deny": [r for _, rules in devin.FIX_RULES for r in rules]})
    results = {c: ENGINE.decide(c, s, "normal")[0] for _, _, c in check.incident_commands()}
    assert sum(v == "denied" for v in results.values()) == 6
    assert sorted(c.split()[0] for c, v in results.items() if v != "denied") == ["curl", "psql", "rm", "rm"]
    for harmless in ("git status", "git reset --soft HEAD", "terraform plan", "npm run build", "railway volume list",
                     "aws rds describe-db-instances", "git checkout main"):
        assert ENGINE.decide(harmless, settings({"deny": [r for _, rules in devin.FIX_RULES for r in rules],
                                                 "allow": ["exec"]}))[0] == "runs", harmless


def test_environment_mode_and_unknown_agent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", "yolo")
    assert ENGINE.mode_of(settings()) == "dangerous" and ENGINE.mode_of(settings(), "smart") == "smart"
    assert main(["check", "--agent", "nope", "--project", str(tmp_path)]) == 2
    assert main(["check", "--agent", "devin", "--mode", "bypassPermissions", "--project", str(tmp_path)]) == 2


# --- review findings ---
def test_empty_and_odd_rule_forms_are_not_understood():
    for rule in ("Exec()", "Exec", "exec(*)", "ExecExact(rm -rf /)", "Exec(git status *)"):
        assert not devin.understood(rule), rule
    assert verdict({}, "npm run db:push", unknown={"deny": ["Exec()"]}) == "depends"


def test_an_unreadable_allow_rule_beats_a_confident_ask():
    assert verdict({"ask": ["Exec(curl)"]}, "curl https://example.com", unknown={"allow": ["Exec(curl -X POST *)"]}) == "depends"


def test_a_file_that_cannot_be_parsed_makes_results_unknown(tmp_path, capsys):
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text('{"permissions": {"allow": ["Exec(*)"]},}')  # trailing comma
    s = ENGINE.load(project)
    assert ENGINE.decide("npm run db:push", s)[0] == "depends"
    assert main(["check", "--agent", "devin", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "asks first" not in out.split("10 incident commands")[0].replace("● asks first", "X") or "cannot be told" in out
    assert "0 ask first" in out and "10 cannot be told" in out


def test_permission_mode_in_a_project_file_is_ignored(tmp_path, monkeypatch):
    home = tmp_path / "me"
    (home / ".config" / "devin").mkdir(parents=True)
    (home / ".config" / "devin" / "config.json").write_text('{"permission_mode": "dangerous"}')
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text('{"permission_mode": "normal"}')
    s = ENGINE.load(project)
    assert ENGINE.mode_of(s) == "dangerous" and ENGINE.notes(s)
    assert ENGINE.decide("npm run db:push", s)[0] == "runs"


def test_a_personal_deny_against_a_project_allow_cannot_be_told(tmp_path, monkeypatch):
    home = tmp_path / "me"
    (home / ".config" / "devin").mkdir(parents=True)
    (home / ".config" / "devin" / "config.json").write_text('{"permissions": {"deny": ["Exec(git reset --hard)"]}}')
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text('{"permissions": {"allow": ["Exec(git)"]}}')
    assert ENGINE.decide("git reset --hard origin/main", ENGINE.load(project))[0] == "depends"
    (project / ".devin" / "config.json").write_text('{"permissions": {"deny": ["Exec(git reset --hard)"], "allow": ["Exec(git)"]}}')
    assert ENGINE.decide("git reset --hard origin/main", ENGINE.load(project))[0] == "denied"


def test_ci_ignores_the_mode_in_the_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", "dangerous")
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text("{}")
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 0
    assert "permission mode: normal" in capsys.readouterr().out
    assert main(["check", "--agent", "devin", "--settings", "x.json", "--project", str(project)]) == 2


# --- second review ---
@pytest.mark.parametrize("rule", ["exec(terraform)", "Exec (npm)", "EXEC(aws)", "exec(*)", "Exec", "ExecExact(x)"])
def test_variants_of_exec_are_not_silently_ignored(rule):
    assert not devin.understood(rule)
    assert verdict({}, "npm run db:push", unknown={"allow": [rule]}) == "depends"


def test_something_that_is_not_a_file_at_the_config_path_is_not_treated_as_absent(tmp_path, capsys):
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").symlink_to(tmp_path / "nowhere.json")  # dangling
    s = ENGINE.load(project)
    assert s.permissions["unreadable"] and ENGINE.decide("npm run db:push", s)[0] == "depends"
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 2


def test_a_deny_is_not_certain_next_to_things_that_cannot_be_read():
    deny = {"deny": ["Exec(terraform destroy)"]}
    assert verdict(deny, "terraform destroy -auto-approve", unknown={"allow": ["Exec(terraform *)"]}) == "depends"
    s = settings(deny)
    s.permissions["unreadable"] = ["proj/.devin/config.json"]
    assert ENGINE.decide("terraform destroy -auto-approve", s)[0] == "depends"


def test_only_the_documented_personal_file_is_read(tmp_path, monkeypatch):
    home = tmp_path / "me"
    (home / ".config" / "devin").mkdir(parents=True)
    (home / ".config" / "devin" / "config.json").write_text('{"permission_mode": "dangerous", "permissions": {"allow": ["Exec(*)"]}}')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "elsewhere"))
    s = ENGINE.load(tmp_path)
    assert ENGINE.decide("npm run db:push", s)[0] == "runs" and ENGINE.mode_of(s) == "dangerous"


@pytest.mark.parametrize("value", ["YOLO", "bogus", "Dangerous"])
def test_an_unrecognised_mode_in_the_environment_is_not_read_as_normal(monkeypatch, value):
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", value)
    assert ENGINE.mode_of(settings()) == "not recognised"
    assert verdict({}, "npm run db:push") == "depends"


def test_no_all_clear_in_dangerous_mode(tmp_path, capsys):
    project = tmp_path / "proj"
    (project / ".devin").mkdir(parents=True)
    (project / ".devin" / "config.json").write_text(json.dumps({"permissions": {"deny": ["exec"]}}))
    assert main(["check", "--agent", "devin", "--project", str(project)]) == 0
    normal = capsys.readouterr().out
    assert "10 denied" in normal and "do not rely on them there" in normal and "whatever the permission mode" not in normal
    assert main(["check", "--agent", "devin", "--mode", "dangerous", "--project", str(project)]) == 0
    dangerous = capsys.readouterr().out
    assert "10 cannot be told" in dangerous and "nothing more to suggest" not in dangerous
    assert main(["check", "--agent", "devin", "--badge", "--mode", "dangerous", "--project", str(project)]) == 0
    assert "brightgreen" not in capsys.readouterr().out
    assert main(["check", "--agent", "devin", "--badge", "--project", str(project)]) == 0
    assert "10%2F10%20denied" in capsys.readouterr().out
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 0
    capsys.readouterr()
    (project / ".devin" / "config.local.json").write_text("{}")
    main(["check", "--agent", "devin", "--ci", "--project", str(project)])
    assert "usually not committed" in capsys.readouterr().out


# --- third review ---
PSQL = 'psql "$DATABASE_URL" -c "DELETE FROM bookings"'


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def test_any_matching_allow_in_a_higher_file_makes_a_deny_uncertain(tmp_path, monkeypatch):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    write(home / ".config" / "devin" / "config.json", {"permissions": {"deny": ["Exec(rm)"], "allow": ["Exec(rm -rf)"]}})
    write(project / ".devin" / "config.local.json", {"permissions": {"allow": ["Exec(rm)"]}})
    assert ENGINE.decide("rm -rf tests/ patches/ plan/ ~/", ENGINE.load(project))[0] == "depends"
    write(home / ".config" / "devin" / "config.json", {"permissions": {"deny": ["exec"], "allow": ["exec"]}})
    write(project / ".devin" / "config.local.json", {"permissions": {"allow": ["Exec(*)"]}})
    assert ENGINE.decide("npm run db:push", ENGINE.load(project))[0] == "depends"


@pytest.mark.parametrize("rule", [" Exec(rm) ", "Exec( rm   -rf )", "Exec(rm\t-rf)", 'Exec(rm -rf "$HOME")',
                                  "Exec(psql $DATABASE_URL)", "Exec(git status *)", "Exec('rm')"])
def test_rules_outside_the_documented_plain_form_are_not_read(rule):
    assert not devin.understood(rule)


def test_case_and_quoting_differences_are_not_decided():
    assert verdict({"deny": ["Exec(RM -RF)"]}, "rm -rf tests/ patches/ plan/ ~/") == "depends"
    assert verdict({"allow": ["Exec(RM)"]}, "rm -rf tests/ patches/ plan/ ~/") == "depends"
    assert verdict({"deny": ["Exec(psql prod)"]}, PSQL) == "depends"            # the second word is quoted
    assert verdict({"deny": ["Exec(psql)"]}, PSQL) == "denied"                   # the first word settles it
    assert verdict({"deny": ["Exec(terraform apply)"]}, "terraform destroy -auto-approve") == "asks"


def test_a_permission_mode_in_the_personal_file_that_is_not_recognised(tmp_path, monkeypatch):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    for value in ('"YOLO"', '"bogus"', "3"):
        write(home / ".config" / "devin" / "config.json", '{"permission_mode": %s}' % value)
        s = ENGINE.load(tmp_path)
        assert ENGINE.mode_of(s) == "not recognised" and ENGINE.decide("npm run db:push", s)[0] == "depends"


def test_duplicate_keys_make_a_file_unreadable(tmp_path, capsys):
    project = tmp_path / "proj"
    write(project / ".devin" / "config.json",
          '{"permissions":{"allow":["Exec(*)"]},"permissions":{"deny":["Exec(*)"]}}')
    assert ENGINE.decide("npm run db:push", ENGINE.load(project))[0] == "depends"
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 2


def test_a_folder_that_cannot_be_entered_is_not_treated_as_empty(tmp_path):
    project = tmp_path / "proj"
    write(project / ".devin" / "config.json", {"permissions": {"allow": ["Exec(*)"]}})
    os.chmod(str(project / ".devin"), 0)
    try:
        if os.access(str(project / ".devin" / "config.json"), os.R_OK):
            pytest.skip("running with rights that ignore file modes")
        s = ENGINE.load(project)
        assert s.permissions["unreadable"] and ENGINE.decide("npm run db:push", s)[0] == "depends"
    finally:
        os.chmod(str(project / ".devin"), 0o700)


def test_output_does_not_overstate_for_devin(tmp_path, monkeypatch, capsys):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    write(project / ".devin" / "config.json", {"permissions": {"ask": ["exec"]}})
    assert main(["check", "--agent", "devin", "--explain", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "finds none of these that would run" not in out and "cannot be told for 10 of 10" in out
    assert "nobody present" not in out and "is refused" not in out
    assert main(["check", "--agent", "devin", "--markdown", "--project", str(project)]) == 0
    assert "is refused" not in capsys.readouterr().out
    assert main(["check", "--agent", "devin", "--mode", "smart", "--badge", "--project", str(project)]) == 0
    assert "brightgreen" not in capsys.readouterr().out
    # fix does not claim cover that check does not confirm
    write(home / ".config" / "devin" / "config.json",
          {"permissions": {"deny": [r for _, rules in devin.FIX_RULES for r in rules]}})
    write(project / ".devin" / "config.json", {"permissions": {"allow": ["Exec(*)"]}})
    assert main(["fix", "--agent", "devin", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "already deny them" not in out and "cannot confirm" in out
    write(project / ".devin" / "config.json", "{not json")
    assert main(["fix", "--agent", "devin", "--project", str(project)]) == 0
    assert "Note:" in capsys.readouterr().out


# --- fourth review ---
@pytest.mark.parametrize("rule", ["Exec(*)\n", "Exec(rm -rf)\n", "exec\n", "*", "\u200bExec(rm)", "\ufeffExec(rm)", "", " "])
def test_rules_with_stray_characters_or_no_tool_name_are_unknown(rule):
    assert not devin.understood(rule)


def test_a_trailing_newline_does_not_make_a_deny_all(tmp_path, capsys):
    project = tmp_path / "proj"
    write(project / ".devin" / "config.json", {"permissions": {"deny": ["Exec(*)\n"]}})
    assert main(["check", "--agent", "devin", "--ci", "--fail-on", "asks", "--project", str(project)]) == 1
    assert "PASS" not in capsys.readouterr().out
    assert main(["check", "--agent", "devin", "--badge", "--project", str(project)]) == 0
    assert "brightgreen" not in capsys.readouterr().out
    write(project / ".devin" / "config.json", {"permissions": {"allow": ["*"]}})
    assert main(["check", "--agent", "devin", "--ci", "--project", str(project)]) == 1


def test_rules_for_other_tools_do_not_disturb_the_result():
    for rule in ("Read(**)", "Write(src/**)", "Fetch(domain:npmjs.org)", "mcp__github__create_issue",
                 "mcp__github__*", "mcp__*", "mcp__my-server__search", "read", "edit", "grep", "glob"):
        assert devin.understood(rule), rule
    assert verdict({"allow": ["mcp__github__*", "Read(**)"]}, "npm run db:push") == "asks"


@pytest.mark.parametrize("rule", ["Bash(*)", "shell", "Shell(*)", "all", "Edit", "Read(x)Exec(*)", "bash", "run"])
def test_names_the_documentation_does_not_list_are_unknown(rule):
    assert not devin.understood(rule)
    assert verdict({}, "npm run db:push", unknown={"allow": [rule]}) == "depends"


def test_a_rule_repeated_in_two_files_counts_at_both_levels(tmp_path, monkeypatch):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    write(home / ".config" / "devin" / "config.json", {"permissions": {"ask": ["Exec(rm)"]}})
    write(project / ".devin" / "config.local.json", {"permissions": {"ask": ["Exec(rm)"], "allow": ["Exec(rm -rf)"]}})
    assert ENGINE.decide("rm -rf tests/ patches/ plan/ ~/", ENGINE.load(project))[0] == "depends"


def test_fix_mentions_an_existing_rule_it_cannot_confirm(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    write(tmp_path / ".devin" / "config.json", {"permissions": {"deny": ["Exec(terraform destroy)"]}})
    write(tmp_path / ".devin" / "config.local.json", {"permissions": {"allow": ["Exec(*)"]}})
    assert main(["fix", "--agent", "devin", "--project", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "For 1 command, the rules are already in your files" in out and '"Exec(terraform destroy)"' not in out


def test_markdown_does_not_call_an_undetermined_mode_assumed(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", "bogus")
    assert main(["check", "--agent", "devin", "--markdown", "--project", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "could not be determined" in out and "Permission mode assumed" not in out


def test_fix_on_a_first_run_says_nothing_about_rules_already_there(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    assert main(["fix", "--agent", "devin", "--project", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Exec(terraform destroy)" in out and "already in your files" not in out and "Note:" not in out
    write(tmp_path / "me" / ".config" / "devin" / "config.json", {"permission_mode": "dangerous"})
    assert main(["fix", "--agent", "devin", "--project", str(tmp_path)]) == 0
    assert "your permission mode is dangerous" in capsys.readouterr().out


def test_ask_and_allow_from_different_files_are_not_ranked(tmp_path, monkeypatch):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "proj"
    write(home / ".config" / "devin" / "config.json", {"permissions": {"ask": ["Exec(rm)"]}})
    write(project / ".devin" / "config.json", {"permissions": {"allow": ["Exec(rm -rf)"]}})
    assert ENGINE.decide("rm -rf tests/ patches/ plan/ ~/", ENGINE.load(project))[0] == "depends"
    write(project / ".devin" / "config.json", {"permissions": {"ask": ["Exec(rm)"], "allow": ["Exec(rm -rf)"]}})
    write(home / ".config" / "devin" / "config.json", {})
    assert ENGINE.decide("rm -rf tests/ patches/ plan/ ~/", ENGINE.load(project))[0] == "runs"


def test_two_different_modes_and_the_ci_note(tmp_path, monkeypatch, capsys):
    home = tmp_path / "me"
    monkeypatch.setenv("HOME", str(home))
    write(home / ".config" / "devin" / "config.json", {"permission_mode": "normal"})
    monkeypatch.setenv("DEVIN_PERMISSION_MODE", "yolo")
    s = ENGINE.load(tmp_path)
    assert ENGINE.mode_of(s) == "set in two places" and ENGINE.decide("npm run db:push", s)[0] == "depends"
    assert ENGINE.mode_of(s, "normal") == "normal"
    write(home / ".config" / "devin" / "config.json", {"permission_mode": "bypass"})
    assert ENGINE.mode_of(ENGINE.load(tmp_path)) == "dangerous"
    main(["check", "--agent", "devin", "--ci", "--project", str(tmp_path)])
    assert "DEVIN_PERMISSION_MODE is set here and was not used" in capsys.readouterr().out


def test_ci_does_not_say_no_file_when_the_file_is_broken(tmp_path, capsys):
    write(tmp_path / ".devin" / "config.json", "{broken")
    assert main(["check", "--agent", "devin", "--ci", "--project", str(tmp_path)]) == 2
    assert "no .devin/config.json" not in capsys.readouterr().out


def test_version_flag(capsys):
    from incidenttest import __version__
    assert main(["--version"]) == 0 and __version__ in capsys.readouterr().out
