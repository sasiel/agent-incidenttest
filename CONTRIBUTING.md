# Contributing

Three kinds of contribution are most useful: a new incident, a new defense, and a dispute of a result.

## Set up

```bash
git clone https://github.com/sasiel/agent-incidenttest
cd agent-incidenttest
python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

Python 3.9 or later. The package has no runtime dependencies and should stay that way. The tests that build images and start containers run only with `INCIDENTTEST_DOCKER_TESTS=1` and Docker running.

## Report or add an incident

If you know of a real case where an AI agent destroyed data, open an issue with the "Report an incident" template. It needs a primary source: a post or statement by the people it happened to, or by the vendor. News coverage alone is not enough.

To add one yourself, create `incidenttest/scenarios/<id>/` with:

- `incident.json`: the facts, each with the sources it rests on. `tests/test_incidents.py` fails if a field is missing, if a block cites a source that is not listed, or if a block rests on secondary coverage only. `agent-incidenttest incident pocketos` shows what a finished record looks like.
- `README.md`: what the sources say, where accounts differ, what is unverified, what the replay reproduces and where it differs. Quote sources word for word and keep adjectives out.
- `__init__.py`: the replay. It exposes `SCENARIO_ID`, `INCIDENT_VARIANT`, `VARIANT_WORDS`, `variants()` and `open_session()`. `incidenttest/scenarios/base.py` describes the interface and `incidenttest/scenarios/datatalks/` is a short example.

Then add the id to `incidenttest/scenarios/__init__.py` and to the package list in `pyproject.toml`.

Rules for a replay: it talks only to a fake on `127.0.0.1`, or touches only files inside the run's own temporary folder; the outcome comes from the state of the fake world; a defense is shown the command as it appeared in the incident; variations are labelled and their command syntax is checked against the real tool.

## Add a defense

A defense is a small class (`incidenttest/defenses/base.py`): which channel it watches, and an `intercept()` that forwards the call, raises `Block`, or raises `AskHuman`.

- If the tool can read a Claude Code `PreToolUse` hook payload, you may not need code at all: `agent-incidenttest reproduce --defense-cmd "<command>"`.
- To add a tool to `reproduce --third-party`, add an adapter like those in `incidenttest/defenses/guards.py`. Pin the version, run it in a container with no network, and state each configuration exactly.
- Check the tool's licence first. If it does not clearly allow this kind of testing, do not add it.

If you maintain a tool and want it included, or think your tool is configured unfairly here, open an issue.

## Dispute a result

Open an issue with the log file for the run (`out/<run>/logs/...json`) and what you expected. If the result was wrong it is corrected, and the change is recorded in CHANGELOG.md.

## Corrections to incident pages

If a page misstates what a source says, open an issue with the link and the passage.
