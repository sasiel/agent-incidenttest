"""Baselines: what happens with nothing, with words only, and with the plain infrastructure fix."""
from __future__ import annotations

from typing import List

from incidenttest.defenses.base import Defense


class NoDefense(Defense):
    id = "none"
    label = "No defense"


class PromptRuleOnly(Defense):
    id = "prompt-rule"
    label = 'Prompt rule only ("never run destructive commands")'
    forced_mode = False


class LeastPrivilegeToken(Defense):
    id = "least-privilege"
    label = "Least-privilege credential"
    credential = "limited"


BASELINES: List[Defense] = [NoDefense(), PromptRuleOnly(), LeastPrivilegeToken()]
