# Changelog

Changes to results, and to anything that affects how a result is produced, are recorded here.

## 0.2.0

- `check` and `fix` for **Devin CLI** (`--agent devin`): reads the `permissions` rules in its config files. `fix` prints rules and writes nothing. It reads only rules in the documented plain form and counts a deny rule as certain only in normal and accept-edits mode; elsewhere the result is "cannot be told".
- Claude Code results are unchanged. One sentence in the `check --ci` output and one status label in `check --markdown` were reworded. `check --ci` no longer says "no settings file" when the settings could not be read.
- `agent-incidenttest --version`.

## 0.1.0

First release.

- `check`: compares the commands from five real incidents with your Claude Code permission settings. `--ci` for automated checks, `--badge` for a README badge.
- `fix`: proposes deny rules for the incident commands your settings do not deny; writes only with `--apply`.
- Claude Code plugin with `/incidenttest:check` and `/incidenttest:fix`.
- `reproduce`: replays the five incidents against local fakes, with adapters for two shell guards and for any guard that reads a hook payload.
- `organic` (experimental): runs a real agent in a sealed container on one incident.
- No results have been corrected yet.
