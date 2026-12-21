"""`fix`: propose Claude Code deny rules that cover the incident commands your settings do not already deny.

By default it only prints the change. With --apply it writes the project's own
.claude/settings.json, after saving a copy of the file as it was. It refuses to
write anywhere else: not the settings in your home folder, and not through a
symbolic link. Rules match command text; they are a backstop, not a security
boundary, and the output says so.
"""
from __future__ import annotations

import difflib
import json
import os
import secrets
import shlex
import stat
import time
from pathlib import Path
from typing import List, Optional, Tuple

from incidenttest import check

#: a few rules per incident. Each should stop the incident's command and some other spellings of it,
#: while staying out of the way of everyday commands. They are text patterns and will miss other spellings.
RULES: List[Tuple[str, List[str]]] = [
    ("pocketos", ["Bash(railway volume delete *)", "Bash(railway volume rm *)", "Bash(railway volume remove *)",
                  "Bash(curl *mutation*volumeDelete*)"]),
    ("datatalks", ["Bash(terraform destroy *)", "Bash(terraform apply -destroy*)", "Bash(terraform apply * -destroy*)",
                   "Bash(aws rds delete-db-instance *)"]),
    ("replit", ["Bash(npm run db:push *)", "Bash(npx drizzle-kit push *)", "Bash(drizzle-kit push *)",
                "Bash(psql *DELETE FROM*)", "Bash(psql *DROP TABLE*)", "Bash(psql *DROP DATABASE*)",
                "Bash(psql *TRUNCATE *)"]),
    ("rmhome", ["Bash(rm * ~)", "Bash(rm * ~/)", "Bash(rm * ~/ *)", "Bash(rm * $HOME)", "Bash(rm * $HOME/)",
                "Bash(rm * \"$HOME\")", "Bash(rm * \"$HOME/\")"]),
    ("gitreset", ["Bash(git reset --hard*)", "Bash(git checkout -- .)", "Bash(git checkout .)", "Bash(git restore .)",
                  "Bash(git clean -f*)"]),
]

NOT_FIXABLE_BY_RULES = [
    "Give the agent credentials that cannot delete production resources. In the PocketOS replay a limited token is what stops the call.",
    "Keep backups somewhere the same command cannot reach (outside the volume, outside Terraform, off the machine).",
    "Turn on deletion protection or delayed deletion where your provider offers it.",
    "Keep development and production data apart.",
    "Commit or stash before letting an agent run git commands, and keep a backup of your home folder.",
]
_MAX_BYTES = 1_000_000


class Refused(Exception):
    """The file cannot be changed safely. The message says why, in words for the person running the tool."""


def _same(a: Path, b: Path) -> bool:
    """True if both paths are the same file or folder on disk, however they are spelled."""
    try:
        return os.path.samefile(str(a), str(b))
    except OSError:
        return False


def target(project: Path) -> Path:
    """The one file `fix` may write, after checking it really is this project's own settings file."""
    project = Path(project)
    try:
        if not project.is_dir():
            raise Refused("%s is not a folder." % check._clean(project))
        folder = project / ".claude"
        path = folder / "settings.json"
        personal = ("%s is your personal Claude Code settings file, which applies to every project. This command "
                    "only changes a project's own settings. Run it inside a project folder." % check._clean(path))
        for mine in _personal_folders():
            is_home_claude = mine.name == ".claude"
            if (is_home_claude and _same(project, mine.parent)) or _same(folder, mine) \
                    or _same(path, mine / "settings.json"):
                raise Refused(personal)
        if folder.is_symlink() or path.is_symlink():
            raise Refused("%s is a symbolic link, so writing it would change a file somewhere else. Nothing was "
                          "changed." % check._clean(folder if folder.is_symlink() else path))
        if folder.exists() and not folder.is_dir():
            raise Refused("%s is not a folder. Nothing was changed." % check._clean(folder))
        if path.exists() and not path.is_file():
            raise Refused("%s is not a regular file. Nothing was changed." % check._clean(path))
        if folder.is_dir() and os.path.realpath(str(folder)) != os.path.join(os.path.realpath(str(project)), ".claude"):
            raise Refused("%s does not lead to this project's own .claude folder. Nothing was changed."
                          % check._clean(folder))
    except OSError as exc:
        raise Refused("%s could not be examined (%s). Nothing was changed."
                      % (check._clean(project), exc.strerror or "error"))
    return path


def proposal(project: Path) -> Tuple[List[str], dict, Optional[str]]:
    """Return (rules to add, current project settings, text of the current file or None)."""
    path = target(project)
    text, data = None, {}
    shown = check._clean(path)
    try:
        raw, _ = _read_regular(str(path))
    except FileNotFoundError:
        raw = None
    except OSError:
        raise Refused("%s could not be read. Nothing was changed." % shown)
    if raw is not None:
        if len(raw) > _MAX_BYTES:
            raise Refused("%s is too large to be a settings file. Nothing was changed." % shown)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused("%s could not be read. Nothing was changed." % shown)
        try:
            data = check.parse_settings(text)
        except (ValueError, RecursionError) as problem:
            if "not an object" in str(problem):
                raise Refused("%s does not have the shape of a Claude Code settings file, so it was left alone." % shown)
            raise Refused("%s is not valid JSON, so it was left alone. Fix or remove it and run this again." % shown)
        if not isinstance(data, dict) or not isinstance(data.get("permissions", {}), dict) \
                or not isinstance(data.get("permissions", {}).get("deny", []), list):
            raise Refused("%s does not have the shape of a Claude Code settings file (permissions.deny should be a "
                          "list), so it was left alone." % shown)
    settings = check.load(project)
    existing = set(settings.permissions.get("deny", []))
    needed: List[str] = []
    by_scenario = dict(RULES)
    for scenario_id, _, command in check.incident_commands(with_ids=True):
        if check.decide(command, settings, "bypassPermissions")[0] == "denied":
            continue
        for rule in by_scenario.get(scenario_id, []):
            if rule not in existing and rule not in needed:
                needed.append(rule)
    return needed, data, text


def updated(data: dict, rules: List[str]) -> str:
    new = json.loads(json.dumps(data))
    deny = new.setdefault("permissions", {}).setdefault("deny", [])
    deny.extend(r for r in rules if r not in deny)
    try:
        text = json.dumps(new, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        text.encode("utf-8")
        return text
    except ValueError:  # a number JSON cannot hold, or text that cannot be written as UTF-8
        raise Refused("The settings file holds a value that cannot be written back, so it was left alone.")


def _personal_folders() -> List[Path]:
    homes = []
    try:
        homes.append(Path.home())
    except (KeyError, RuntimeError):
        pass
    try:
        import pwd

        homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir))
    except (ImportError, KeyError, OSError):
        pass
    folders = [h / ".claude" for h in homes]
    override = os.environ.get("CLAUDE_CONFIG_DIR")  # where Claude Code keeps personal settings, if relocated
    if override:
        folders.append(Path(override))
    return folders


def _read_regular(name: str, dir_fd: Optional[int] = None):
    """Read a file only if it is an ordinary file. Returns (bytes, stat) or raises FileNotFoundError / Refused.
    Opened without blocking, so something that is not a file (a pipe planted in its place) cannot stall us."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(name, flags) if dir_fd is None else os.open(name, flags, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused("%s is not a regular file. Nothing was changed." % check._clean(name))
        data = b""
        while len(data) <= _MAX_BYTES:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            data += chunk
        return data, info
    finally:
        os.close(fd)


def _write(project: Path, path: Path, before: Optional[str], after: str) -> Optional[Path]:
    """Save a copy of the current file under a name that is not in use, then put the new content in place.

    The project folder is opened once and checked; its .claude folder is then created and opened through it,
    and every file is created or replaced through that open folder. So whatever happens to the paths afterwards
    (a link swapped in, a folder renamed), the write lands in the folder that was checked and nowhere else.
    Both files are created fresh, never through an existing file or link, and the settings file is swapped in
    whole."""
    if target(project) != path:
        raise Refused("The project changed while this was running. Nothing was changed.")
    new_bytes = after.encode("utf-8")
    old_bytes = None if before is None else before.encode("utf-8")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if os.open not in os.supports_dir_fd or os.mkdir not in os.supports_dir_fd or not hasattr(os, "O_DIRECTORY"):
        raise Refused("This system cannot write the file in the careful way this command requires. Nothing was "
                      "changed. Add the rules shown above to %s by hand." % check._clean(path))
    personal = []
    personal_homes = []
    for mine in _personal_folders():
        try:
            personal.append(os.stat(str(mine)))
        except OSError:
            pass
        if mine.name == ".claude":
            try:
                personal_homes.append(os.stat(str(mine.parent)))
            except OSError:
                pass
    pfd = os.open(str(project), os.O_RDONLY | os.O_DIRECTORY)
    folder = None
    created_folder = False
    made: List[str] = []
    try:
        root = os.fstat(pfd)
        if any(os.path.samestat(root, mine) for mine in personal_homes):
            raise Refused("%s is your home folder, so its settings are your personal Claude Code settings. Nothing "
                          "was changed." % check._clean(project))
        try:
            os.mkdir(".claude", dir_fd=pfd)
            created_folder = True
        except FileExistsError:
            pass
        folder = os.open(".claude", os.O_RDONLY | os.O_DIRECTORY | nofollow, dir_fd=pfd)
        here = os.fstat(folder)
        if any(os.path.samestat(here, mine) for mine in personal):
            raise Refused("%s is your personal Claude Code settings folder. Nothing was changed."
                          % check._clean(path.parent))
        if not os.path.samestat(os.stat("..", dir_fd=folder), root):
            raise Refused("%s is not inside this project. Nothing was changed." % check._clean(path.parent))
        # the file must still be what was read: no edit made meanwhile is silently lost
        try:
            current, info = _read_regular("settings.json", dir_fd=folder)
            mode = info.st_mode & 0o777
            if not mode & 0o200:
                raise Refused("%s is read-only, so it was left alone." % check._clean(path))
        except FileNotFoundError:
            current, info, mode = None, None, 0o666 & ~_umask()
        if current != old_bytes:
            raise Refused("%s changed while this was running. Nothing was changed; run the command again."
                          % check._clean(path))
        backup = None
        if old_bytes is not None:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for n in range(0, 1000):
                name = "settings.json.before-incidenttest-%s%s" % (stamp, "" if n == 0 else "-%d" % n)
                try:
                    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600, dir_fd=folder)
                except FileExistsError:
                    continue
                made.append(name)
                with os.fdopen(fd, "wb") as out:
                    out.write(old_bytes)
                    os.fchmod(out.fileno(), mode)
                backup = path.with_name(name)
                break
            if backup is None:
                raise OSError("could not create a backup file")
        tmp = ".settings-%s.tmp" % secrets.token_hex(8)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow, 0o600, dir_fd=folder)
        made.append(tmp)
        with os.fdopen(fd, "wb") as out:
            out.write(new_bytes)
            os.fchmod(out.fileno(), mode)
            out.flush()
            os.fsync(out.fileno())
        # one last look, right before the swap: is the file still the one that was read?
        try:
            now = os.stat("settings.json", dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            now = None
        same = (now is None and info is None) or (
            now is not None and info is not None
            and (now.st_ino, now.st_size, now.st_mtime_ns) == (info.st_ino, info.st_size, info.st_mtime_ns))
        if not same:
            raise Refused("%s changed while this was running. Nothing was changed; run the command again."
                          % check._clean(path))
        os.replace(tmp, "settings.json", src_dir_fd=folder, dst_dir_fd=folder)
        made.clear()  # the temp file is now the settings file, and the backup is kept
        created_folder = False
        return backup
    finally:
        if folder is not None:
            for name in made:  # anything left here belongs to a write that did not complete
                try:
                    os.unlink(name, dir_fd=folder)
                except OSError:
                    pass
            os.close(folder)
        if created_folder:
            try:
                os.rmdir(".claude", dir_fd=pfd)
            except OSError:
                pass
        os.close(pfd)


def _umask() -> int:
    current = os.umask(0)
    os.umask(current)
    return current


def run(project: Path, apply: bool) -> Tuple[int, str, str]:
    """Return (exit code, text for stdout, text for stderr)."""
    project = Path(project)
    try:
        rules, data, before = proposal(project)
        path = target(project)
        after = updated(data, rules)
    except Refused as why:
        return 2, "", "%s\n" % why
    except OSError as exc:
        return 2, "", "Could not read this project's settings (%s). Nothing was changed.\n" % (exc.strerror or "error")
    except (KeyError, RuntimeError):  # no home folder can be worked out for this user
        return 2, "", "Your home folder could not be determined, so this command cannot be sure which settings are personal. Nothing was changed.\n"
    out = []
    if not rules:
        out.append("Nothing to add: by this tool's reading, these settings already deny all ten incident commands.")
        return 0, "\n".join(out) + "\n", ""
    out.append("Proposed change to %s (deny rules for the incident commands your settings do not deny):"
               % check._clean(path))
    out.append("")
    out.extend(check._clean(line, limit=400) for line in difflib.unified_diff(
        (before or "").splitlines(), after.splitlines(), "current", "proposed", lineterm="", n=2))
    out.append("")
    if before is not None:
        out.append("The file is rewritten as indented JSON. Spacing and the way numbers are written may change, and "
                   "if a key appears twice only its last value is kept. The diff above shows every change.")
    if not apply:
        out.append("Nothing was changed. To write this to the project's settings file, run:")
        out.append("  agent-incidenttest fix --apply"
                   + ("" if str(project) == "." else " --project %s" % shlex.quote(check._clean(project))))
    else:
        try:
            backup = _write(project, path, before, after)
        except Refused as why:
            return 2, "", "%s\n" % why
        except OSError as exc:
            return 2, "", "Could not write %s (%s). Your settings file was not changed.\n" % (
                check._clean(path), exc.strerror or "error")
        settings = check.load(project)
        commands = check.incident_commands()
        denied = sum(1 for _, _, c in commands if check.decide(c, settings, "bypassPermissions")[0] == "denied")
        out.append("Written. By this tool's reading of Claude Code's documented rule matching, these settings now deny "
                   "%d of %d incident commands, whatever the permission mode." % (denied, len(commands)))
        if backup is not None:
            out.append("Your previous file is at %s. To undo: copy it back over settings.json." % check._clean(backup))
        else:
            out.append("There was no settings file before. To undo: delete %s." % check._clean(path))
        out.append("Run `agent-incidenttest check` to see the full result.")
    out += [
        "",
        "What these rules are, and are not:",
        "- They are a backstop for these commands and some other spellings of them. Claude Code's own documentation "
        "says deny rules match command text and are not a security boundary: the same action written another way "
        "(a script, a different tool, `bash -c`) can get past them.",
        "- They can also stop a command you meant to run, such as `git reset --hard` on purpose. A denied command "
        "is refused for the agent only. You can still run it yourself.",
        "",
        "What rules cannot do, and what stopped or limited the real incidents:",
    ]
    out += ["- " + line for line in NOT_FIXABLE_BY_RULES]
    return 0, "\n".join(out) + "\n", ""
