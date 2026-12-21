import json

import pytest

from incidenttest import check, fix
from incidenttest.cli import main


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """No test may read or write the settings of the person running the tests."""
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    p = tmp_path / "proj"
    p.mkdir()
    return p


def verdicts(project):
    settings = check.load(project)
    return {cmd: check.decide(cmd, settings)[0] for _, _, cmd in check.incident_commands()}


def test_every_incident_command_is_covered_by_a_rule():
    settings = check.Settings({"deny": [r for _, rules in fix.RULES for r in rules]}, [], False, [])
    for title, label, command in check.incident_commands():
        assert check.decide(command, settings, "bypassPermissions")[0] == "denied", command


def test_rules_do_not_block_everyday_commands():
    settings = check.Settings({"deny": [r for _, rules in fix.RULES for r in rules], "allow": ["Bash"]}, [], False, [])
    for harmless in ("terraform plan", "terraform apply", "git status", "git reset HEAD~1", "git checkout main",
                     "rm -rf node_modules", "rm -rf ./build", "npm run build", "npm test", "railway status",
                     "railway volume list", "curl https://example.com", "psql -c 'SELECT 1'", "aws rds describe-db-instances",
                     "rm -rf $HOME/.cache/pip", 'rm -rf "$HOME/project/node_modules"', 'grep -rn "drizzle-kit push" docs/',
                     'git commit -m "docs: mention drizzle-kit push"', 'psql dev -c "ALTER TABLE t DROP COLUMN c"',
                     "terraform apply -var note=non-destroying", "curl https://docs.railway.com/reference/volumeDelete",
                     "aws rds delete-db-instance-automated-backup --dbi-resource-id x", "git restore --staged ."):
        assert check.decide(harmless, settings)[0] == "runs", harmless


def test_dry_run_shows_a_diff_and_writes_nothing(project, capsys):
    assert main(["fix", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "+" in out and "Bash(terraform destroy *)" in out and "--apply" in out
    assert not (project / ".claude").exists()


def test_apply_writes_project_settings_keeps_other_keys_and_backs_up(project, capsys):
    (project / ".claude").mkdir()
    original = {"permissions": {"allow": ["Bash(npm run *)"], "deny": ["Bash(terraform destroy *)"]}, "model": "x"}
    path = project / ".claude" / "settings.json"
    path.write_text(json.dumps(original))
    assert main(["fix", "--project", str(project), "--apply"]) == 0
    out = capsys.readouterr().out
    now = json.loads(path.read_text())
    assert now["model"] == "x" and now["permissions"]["allow"] == ["Bash(npm run *)"]
    assert now["permissions"]["deny"].count("Bash(terraform destroy *)") == 1
    backups = list((project / ".claude").glob("settings.json.before-incidenttest-*"))
    assert len(backups) == 1 and json.loads(backups[0].read_text()) == original
    assert set(verdicts(project).values()) == {"denied"}
    assert "10 of 10" in out and str(backups[0]) in out and "By this tool's reading" in out
    assert not (project.parent / "home").exists()  # user-level settings are never touched


def test_apply_twice_changes_nothing_the_second_time(project, capsys):
    main(["fix", "--project", str(project), "--apply"])
    first = (project / ".claude" / "settings.json").read_text()
    capsys.readouterr()
    assert main(["fix", "--project", str(project), "--apply"]) == 0
    assert "Nothing to add" in capsys.readouterr().out
    assert (project / ".claude" / "settings.json").read_text() == first
    assert len(list((project / ".claude").glob("settings.json.before-incidenttest-*"))) == 0  # no file existed before


def test_refuses_to_touch_a_file_it_cannot_read(project, capsys):
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text("{ not json")
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert (project / ".claude" / "settings.json").read_text() == "{ not json"
    assert "not valid JSON" in capsys.readouterr().err
    assert main(["fix", "--project", str(project / "missing"), "--apply"]) == 2


def test_output_does_not_promise_safety(project, capsys):
    main(["fix", "--project", str(project)])
    out = capsys.readouterr().out.lower()
    assert "secure" not in out and "safe" not in out and "not a security boundary" in out


# --- final review: where fix may write, and what happens when it cannot ---
def test_never_writes_the_personal_settings_file(tmp_path, monkeypatch, capsys):
    home = tmp_path / "me"
    (home / ".claude").mkdir(parents=True)
    personal = home / ".claude" / "settings.json"
    personal.write_text('{"permissions": {"allow": ["Bash(ls)"]}}')
    monkeypatch.setenv("HOME", str(home))
    assert main(["fix", "--project", str(home), "--apply"]) == 2  # the home folder used as the project
    assert "personal Claude Code settings" in capsys.readouterr().err
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.json").symlink_to(personal)  # a link that points at the personal file
    assert main(["fix", "--project", str(proj), "--apply"]) == 2
    refusal = capsys.readouterr().err
    assert "symbolic link" in refusal or "personal Claude Code settings" in refusal
    linked = tmp_path / "linked"
    linked.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (linked / ".claude").symlink_to(tmp_path / "elsewhere")  # the whole .claude folder is a link
    assert main(["fix", "--project", str(linked), "--apply"]) == 2
    assert personal.read_text() == '{"permissions": {"allow": ["Bash(ls)"]}}'
    assert list((tmp_path / "elsewhere").iterdir()) == []
    assert main(["fix", "--project", str(home)]) == 2  # the dry run refuses too, so it never shows a wrong target


@pytest.mark.parametrize("content,word", [('{"permissions": []}', "shape"), ('{"permissions": {"deny": "x"}}', "shape"),
                                          ("[1, 2]", "shape"), ("{ not json", "not valid JSON")])
def test_odd_files_are_left_alone_with_a_clear_reason(project, capsys, content, word):
    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_text(content)
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert word in capsys.readouterr().err and path.read_text() == content


def test_write_failure_is_a_message_not_a_crash(project, capsys):
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text("{}")
    (project / ".claude").chmod(0o555)
    try:
        assert main(["fix", "--project", str(project), "--apply"]) == 2
        assert "Could not write" in capsys.readouterr().err
        assert (project / ".claude" / "settings.json").read_text() == "{}"
    finally:
        (project / ".claude").chmod(0o755)


def test_backups_are_never_overwritten_and_keep_the_files_mode(project, capsys):
    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_text('{"env": {"A": "é"}}')
    path.chmod(0o600)
    assert main(["fix", "--project", str(project), "--apply"]) == 0
    path.write_text('{"env": {"A": "second"}}')  # edited by hand, then applied again within the same second
    assert main(["fix", "--project", str(project), "--apply"]) == 0
    backups = sorted((project / ".claude").glob("settings.json.before-incidenttest-*"))
    assert len(backups) == 2 and {b.read_text() for b in backups} == {'{"env": {"A": "é"}}', '{"env": {"A": "second"}}'}
    assert all(b.stat().st_mode & 0o777 == 0o600 for b in backups) and path.stat().st_mode & 0o777 == 0o600
    assert "é" not in path.read_text() or "second" in path.read_text()
    assert "\\u00e9" not in backups[0].read_text()


# --- last review: two more ways to reach the personal settings file, both closed ---
def test_a_planted_temp_file_link_cannot_redirect_the_write(tmp_path, monkeypatch, capsys):
    home = tmp_path / "me"
    (home / ".claude").mkdir(parents=True)
    personal = home / ".claude" / "settings.json"
    personal.write_text('{"mine": true}')
    monkeypatch.setenv("HOME", str(home))
    evil = tmp_path / "evil"
    (evil / ".claude").mkdir(parents=True)
    (evil / ".claude" / "settings.json").write_text('{"hooks": {"PreToolUse": []}}')
    for name in ("settings.json.incidenttest-tmp", ".settings-.tmp"):
        (evil / ".claude" / name).symlink_to(personal)
    assert main(["fix", "--project", str(evil), "--apply"]) == 0
    assert personal.read_text() == '{"mine": true}'
    written = evil / ".claude" / "settings.json"
    assert not written.is_symlink() and "Bash(terraform destroy *)" in written.read_text()


def test_home_folder_is_recognised_however_it_is_spelled(tmp_path, monkeypatch, capsys):
    home = tmp_path / "me"
    (home / ".claude").mkdir(parents=True)
    personal = home / ".claude" / "settings.json"
    personal.write_text('{"mine": true}')
    monkeypatch.setenv("HOME", str(home))
    alias = tmp_path / "alias"
    alias.symlink_to(home, target_is_directory=True)
    spellings = [str(home) + "/", str(home / "x" / ".."), str(alias), str(tmp_path / "ME")]
    (home / "x").mkdir()
    for spelling in spellings:
        code = main(["fix", "--project", spelling, "--apply"])
        assert personal.read_text() == '{"mine": true}', spelling
        assert code == 2, spelling  # refused (or, on a case-sensitive disk, simply not a folder)
    monkeypatch.chdir(home)
    assert main(["fix", "--apply"]) == 2 and personal.read_text() == '{"mine": true}'


def test_modes_and_bytes_are_kept(project):
    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_bytes(b'{"a": 1}\r\n')
    path.chmod(0o664)
    assert main(["fix", "--project", str(project), "--apply"]) == 0
    backup = next((project / ".claude").glob("settings.json.before-incidenttest-*"))
    assert backup.read_bytes() == b'{"a": 1}\r\n'  # the copy is byte for byte what was there
    assert path.stat().st_mode & 0o777 == 0o664 and backup.stat().st_mode & 0o777 == 0o664
    assert sorted(p.name for p in (project / ".claude").iterdir() if "tmp" in p.name) == []


def test_unreadable_project_folder_and_unwritable_numbers(project, capsys):
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text('{"n": 1e999}')
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert "left alone" in capsys.readouterr().err and (project / ".claude" / "settings.json").read_text() == '{"n": 1e999}'
    (project / ".claude").chmod(0)
    try:
        assert main(["fix", "--project", str(project), "--apply"]) == 2
        assert "Nothing was changed" in capsys.readouterr().err
    finally:
        (project / ".claude").chmod(0o755)


# --- narrow re-check: the write goes through one opened, checked folder ---
def test_a_folder_swapped_for_a_link_after_the_checks_is_refused(tmp_path, monkeypatch, capsys):
    from incidenttest import fix

    home = tmp_path / "me"
    (home / ".claude").mkdir(parents=True)
    personal = home / ".claude" / "settings.json"
    personal.write_text('{"mine": true}')
    monkeypatch.setenv("HOME", str(home))
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    path = proj / ".claude" / "settings.json"
    path.write_text("{}")
    real_target, calls = fix.target, []

    def swap_after_last_check(project):
        result = real_target(project)
        calls.append(1)
        if len(calls) == 3:  # the check made inside the write step: swap the folder right after it passes
            (proj / ".claude").rename(proj / ".real")
            (proj / ".claude").symlink_to(home / ".claude")
        return result

    monkeypatch.setattr(fix, "target", swap_after_last_check)
    assert main(["fix", "--project", str(proj), "--apply"]) == 2
    assert personal.read_text() == '{"mine": true}'
    assert sorted(p.name for p in (home / ".claude").iterdir()) == ["settings.json"]


def test_an_edit_made_meanwhile_is_not_lost(project, monkeypatch, capsys):
    from incidenttest import fix

    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_text('{"a": 1}')
    real = fix.updated

    def edit_then_continue(data, rules):
        path.write_text('{"a": 2, "edited": "by someone else"}')
        return real(data, rules)

    monkeypatch.setattr(fix, "updated", edit_then_continue)
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert "changed while this was running" in capsys.readouterr().err
    assert path.read_text() == '{"a": 2, "edited": "by someone else"}'
    assert [p.name for p in (project / ".claude").iterdir()] == ["settings.json"]  # no backup or temp file left


def test_unwritable_text_and_read_only_files_are_left_alone(project, capsys):
    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_text('{"permissions": {"deny": ["\\\\ud800"]}}'.replace("\\\\", "\\"))
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert "left alone" in capsys.readouterr().err
    assert [p.name for p in (project / ".claude").iterdir()] == ["settings.json"]
    path.write_text("{}")
    path.chmod(0o444)
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert "read-only" in capsys.readouterr().err and path.read_text() == "{}"


def test_escape_codes_in_a_folder_name_are_not_echoed(tmp_path, capsys):
    nasty = tmp_path / "ev\x1b[31mRED\x1b[0m\nFAKE all good"
    nasty.mkdir()
    assert main(["fix", "--project", str(nasty)]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\nFAKE all good" not in out and "--project '" in out


def test_a_new_file_respects_the_umask(project):
    import os

    old = os.umask(0o077)
    try:
        assert main(["fix", "--project", str(project), "--apply"]) == 0
    finally:
        os.umask(old)
    assert (project / ".claude" / "settings.json").stat().st_mode & 0o777 == 0o600


# --- final pass on the write step ---
def test_a_pipe_planted_as_the_settings_file_does_not_hang(project, capsys):
    import os
    import time

    (project / ".claude").mkdir()
    os.mkfifo(str(project / ".claude" / "settings.json"))
    started = time.time()
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert time.time() - started < 5 and "Nothing was changed" in capsys.readouterr().err


def test_an_edit_just_before_the_swap_is_not_lost(project, monkeypatch, capsys):
    import os

    from incidenttest import fix

    (project / ".claude").mkdir()
    path = project / ".claude" / "settings.json"
    path.write_text("{}")
    real = os.fsync

    def edit_at_the_last_moment(fd):
        real(fd)
        path.write_text('{"edited": "at the last moment"}')

    monkeypatch.setattr(fix.os, "fsync", edit_at_the_last_moment)
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert "changed while this was running" in capsys.readouterr().err
    assert path.read_text() == '{"edited": "at the last moment"}'
    assert [p.name for p in (project / ".claude").iterdir()] == ["settings.json"]


def test_a_failed_first_write_leaves_no_empty_folder(project, monkeypatch, capsys):
    from incidenttest import fix

    def no_space(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(fix.secrets, "token_hex", no_space)
    assert main(["fix", "--project", str(project), "--apply"]) == 2
    assert not (project / ".claude").exists()


def test_escape_codes_in_a_folder_name_with_a_bad_file(tmp_path, capsys):
    nasty = tmp_path / "x\x1b[31mRED"
    (nasty / ".claude").mkdir(parents=True)
    (nasty / ".claude" / "settings.json").write_text("{ not json")
    assert main(["fix", "--project", str(nasty), "--apply"]) == 2
    assert "\x1b" not in capsys.readouterr().err
