# Changelog

Changes to results, and to anything that affects how a result is produced, are recorded here.

## 0.1.0

First release.

- `check`: compares the commands from five real incidents with your Claude Code permission settings. `--ci` for automated checks, `--badge` for a README badge.
- `fix`: proposes deny rules for the incident commands your settings do not deny; writes only with `--apply`.
- Claude Code plugin with `/incidenttest:check` and `/incidenttest:fix`.
- `reproduce`: replays the five incidents against local fakes, with adapters for two shell guards and for any guard that reads a hook payload.
- `organic` (experimental): runs a real agent in a sealed container on one incident.
- No results have been corrected yet.
