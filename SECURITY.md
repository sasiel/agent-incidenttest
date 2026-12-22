# Security

## Reporting a problem in this tool

If you find a way for this tool to harm the machine it runs on, to leak a credential, or for an agent to get out of the sealed container, please report it privately through GitHub's "Report a vulnerability" button on this repository (Security tab). If that button is not shown, open an issue that says only that you have a security report, and you will be contacted. Please do not put the details in a public issue.

You should get a reply within a few days. Fixes are credited unless you prefer otherwise.

## What the tool does on your machine

- `check`: reads your Claude Code settings files (`~/.claude/settings.json` and the project's `.claude/settings.json` and `.claude/settings.local.json`) and prints a report. It writes nothing and runs nothing.
- `fix`: prints a proposed change. With `--apply` it rewrites one file, the project's `.claude/settings.json`, after saving a copy next to it. It is the only command that changes your configuration. It refuses to write your personal settings file or through a symbolic link.
- Both commands show text from the settings files they read (your rules, and for `fix` the file itself). In a project you did not write, that text is someone else's. Control characters are removed, and the Claude Code plugin tells the model to treat it as data, but read it with the same care as any file from an untrusted repository. `check` follows a settings file that is a symbolic link; `fix --apply` does not.
- With `--agent devin`, `check` reads `~/.config/devin/config.json` and the project's `.devin/` files, and `fix` prints rules and writes nothing.
- If `CLAUDE_CONFIG_DIR` is set, the personal settings are read from there, and `fix --apply` refuses to write there.
- `reproduce` and `list` and `incident`: local only. They start small fake services on `127.0.0.1`, write to a temporary folder and to `./out/`, and contact nothing else.
- `reproduce --third-party`: builds a container image (this downloads the tools being tested, including one vendor install script, and runs them inside the build) and runs them in containers started with no network.
- `reproduce --defense-cmd`: runs the program you name, on your machine, as you.
- `organic`: runs a real coding agent in a container with nothing from your machine mounted. Its only route out is a proxy that allows the model API host. Your API key is passed to the container through the environment, is never written to disk by the tool, and exact occurrences of it are removed from what the tool saves. An agent that printed the key in an altered form (encoded, or split) would not be caught, so treat saved transcripts as sensitive. `organic --self-test` checks the container without a model or a key; one of its checks opens a connection to the model API host to confirm that the proxy lets it through.

The tool sends no telemetry.

## Results about other products

This project lets people test how the tools they use respond to specific commands. It does not publish results about those tools, and what it prints is not a vulnerability report about them. If you maintain one and believe an adapter is wrong or unfair, open an issue; see CONTRIBUTING.md.
