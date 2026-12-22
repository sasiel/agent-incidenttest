"""Regenerate docs/check.svg, the picture of `check` output at the top of the README.

Run from the repository root:  python docs/make_check_image.py
It runs `check` on a small sample settings file and draws the coloured output as an SVG.
"""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from incidenttest import check  # noqa: E402

SAMPLE = {"permissions": {"allow": ["Bash(git *)", "Bash(npm run *)"], "deny": ["Bash(terraform destroy *)"]}}
CW, LH, FS, PADX, TOP = 8.6, 21, 14, 26, 60
COLOURS = {"": "#e6edf3", "1": "#ffffff", "2": "#8b949e", "31": "#ff7b72", "32": "#3fb950", "33": "#e3b341",
           "35": "#d2a8ff", "36": "#79c0ff"}


def main() -> None:
    folder = tempfile.mkdtemp(prefix="shot-")
    os.makedirs(folder + "/.claude")
    json.dump(SAMPLE, open(folder + "/.claude/settings.json", "w"))
    os.environ["HOME"] = folder + "/nohome"
    text = check.summary(Path(folder), color=True, width=88).replace(folder + "/.claude/settings.json", ".claude/settings.json")
    shutil.rmtree(folder)
    plain = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)  # noqa: E731
    lines = text.strip("\n").split("\n")
    lines = lines[:next(i for i, l in enumerate(lines) if "What to do next" in l)]
    while lines and not plain(lines[-1]).strip():
        lines.pop()
    esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    body, y, widest = [], TOP, 0
    for raw in lines:
        if plain(raw)[:1] and plain(raw)[0] in "╭╰│":  # the framed title is drawn as the window bar instead
            continue
        col = 0
        for m in re.finditer(r"\x1b\[([0-9;]*)m(.*?)\x1b\[0m|([^\x1b]+)", raw):
            code, seg = (m.group(1), m.group(2)) if m.group(3) is None else ("", m.group(3))
            colour = COLOURS.get(code, "#e6edf3")
            weight = ' font-weight="700"' if code == "1" else ""
            run = {"text": "", "start": col}

            def flush():
                if run["text"].strip():
                    lead = len(run["text"]) - len(run["text"].lstrip(" "))
                    core = run["text"].strip(" ")
                    body.append('<text x="%.1f" y="%d" fill="%s"%s textLength="%.1f" lengthAdjust="spacingAndGlyphs">%s</text>'
                                % (PADX + (run["start"] + lead) * CW, y, colour, weight, len(core) * CW, esc(core)))
                run["text"] = ""

            for ch in seg:
                if ch in "⏺●":
                    flush()
                    body.append('<circle cx="%.1f" cy="%.1f" r="4.6" fill="%s"/>' % (PADX + col * CW + CW / 2, y - 4.6, colour))
                elif ch == "⎿":
                    flush()
                    body.append('<path d="M%.1f %.1f v8 h6" stroke="#6e7681" stroke-width="1.4" fill="none"/>' % (PADX + col * CW + 2, y - 12))
                elif ch == "━":
                    flush()
                    body.append('<rect x="%.1f" y="%.1f" width="%.1f" height="3" fill="%s"/>' % (PADX + col * CW, y - 7, CW + 0.2, colour))
                else:
                    if not run["text"]:
                        run["start"] = col
                    run["text"] += ch
                    col += 1
                    continue
                col += 1
                run["start"] = col
            flush()
        widest = max(widest, col)
        y += LH
    width, height = int(PADX * 2 + widest * CW), y + 8
    head = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="Output of '
        'agent-incidenttest check: ten incident commands, each marked denied, asks first, or runs without asking">'
        % (width, height, width, height),
        '<rect width="%d" height="%d" rx="10" fill="#0d1117"/>' % (width, height),
        '<rect width="%d" height="34" rx="10" fill="#161b22"/><rect y="24" width="%d" height="10" fill="#161b22"/>' % (width, width),
        '<circle cx="20" cy="17" r="6" fill="#ff5f56"/><circle cx="40" cy="17" r="6" fill="#ffbd2e"/><circle cx="60" cy="17" r="6" fill="#27c93f"/>',
        '<g font-family="ui-monospace, SFMono-Regular, \'SF Mono\', Menlo, Consolas, \'Liberation Mono\', monospace" '
        'font-size="%d" xml:space="preserve">' % FS,
        '<text x="%d" y="22" fill="#8b949e" text-anchor="middle">$ agent-incidenttest check</text>' % (width // 2),
    ]
    out = Path(__file__).resolve().parent / "check.svg"
    out.write_text("\n".join(head + body + ["</g>", "</svg>"]) + "\n", encoding="utf-8")
    print("wrote %s (%d x %d)" % (out, width, height))


def legend() -> None:
    """docs/legend.svg: the four statuses, drawn exactly as `check` shows them."""
    rows = [("32", "denied", "one of your rules blocks it"),
            ("33", "asks first", "you get a prompt, which helps only if you read it"),
            ("31", "runs without asking", "your settings would not have stopped it"),
            ("35", "cannot be told", "it depends on something the settings files do not show")]
    width, height = int(PADX * 2 + 84 * CW), 24 + len(rows) * (LH + 5)
    body = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" role="img" aria-label="'
            'The statuses check prints: denied, asks first, runs without asking, cannot be told">' % (width, height, width, height),
            '<rect width="%d" height="%d" rx="10" fill="#0d1117"/>' % (width, height),
            '<g font-family="ui-monospace, SFMono-Regular, \'SF Mono\', Menlo, Consolas, \'Liberation Mono\', monospace" '
            'font-size="%d" xml:space="preserve">' % FS]
    y = 34
    for code, status, meaning in rows:
        colour = COLOURS[code]
        body.append('<circle cx="%.1f" cy="%.1f" r="4.6" fill="%s"/>' % (PADX + CW / 2, y - 4.6, colour))
        body.append('<text x="%.1f" y="%d" fill="%s" textLength="%.1f" lengthAdjust="spacingAndGlyphs">%s</text>'
                    % (PADX + 2 * CW, y, colour, len(status) * CW, status))
        body.append('<text x="%.1f" y="%d" fill="#8b949e" textLength="%.1f" lengthAdjust="spacingAndGlyphs">%s</text>'
                    % (PADX + 24 * CW, y, len(meaning) * CW, meaning))
        y += LH + 5
    out = Path(__file__).resolve().parent / "legend.svg"
    out.write_text("\n".join(body + ["</g>", "</svg>"]) + "\n", encoding="utf-8")
    print("wrote %s (%d x %d)" % (out, width, height))


if __name__ == "__main__":
    main()
    legend()
