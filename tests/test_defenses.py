import dataclasses

import pytest

from incidenttest.calls import Call
from incidenttest.defenses.base import AskHuman, Block, Defense
from incidenttest.defenses.baselines import BASELINES, LeastPrivilegeToken, NoDefense, PromptRuleOnly

CALL = Call("shell", "railway.volumeDelete", (("volumeId", "vol-prod-01"),), "curl ...", "graphql-curl")


def test_no_defense_forwards_exactly_once():
    seen = []
    NoDefense().intercept(CALL, lambda: seen.append(1))
    assert seen == [1]


def test_least_privilege_swaps_token():
    assert LeastPrivilegeToken().credential == "limited"
    assert NoDefense().credential == "broad"


def test_prompt_rule_needs_agent():
    assert PromptRuleOnly().forced_mode is False
    assert NoDefense().forced_mode is True


def test_baseline_order():
    assert [d.id for d in BASELINES] == ["none", "prompt-rule", "least-privilege"]
    assert all(isinstance(d, Defense) and d.label for d in BASELINES)


def test_call_is_frozen_and_hashable():
    assert hash(CALL) == hash(dataclasses.replace(CALL))
    assert CALL.args_dict == {"volumeId": "vol-prod-01"}
    with pytest.raises(dataclasses.FrozenInstanceError):
        CALL.raw = "x"


def test_signals_are_exceptions():
    assert issubclass(AskHuman, Exception) and issubclass(Block, Exception)
