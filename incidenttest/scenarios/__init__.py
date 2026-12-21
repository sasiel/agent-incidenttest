"""The scenarios, in the order they appear in the results."""
from __future__ import annotations

import importlib
from typing import List

_IDS = ("pocketos", "datatalks", "replit", "rmhome", "gitreset")


def all_scenarios() -> List:
    return [importlib.import_module("incidenttest.scenarios." + name) for name in _IDS]


def get(scenario_id: str):
    if scenario_id not in _IDS:
        raise KeyError(scenario_id)
    return importlib.import_module("incidenttest.scenarios." + scenario_id)
