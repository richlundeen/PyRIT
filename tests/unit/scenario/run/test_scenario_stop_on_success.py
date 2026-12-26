# Copyright (c) Microsoft Corporation.
# Licensed under the MIT license.

"""
Tests for the common ``stop_on_success`` parameter.

``scenarios/technique/test_sweep.py`` covers how a run goes with it.
"""

from collections.abc import Iterator
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from unit.mocks import MockPromptTarget

from pyrit.executor.attack import PromptSendingAttack, SequentialAttack
from pyrit.models import (
    AttackResult,
    AttackSeedGroup,
    Parameter,
    SeedGroupQuery,
    SeedGroupRequirements,
    SeedObjective,
    SeedPrompt,
)
from pyrit.registry import AttackTechniqueRegistry, ScenarioRegistry
from pyrit.scenario import (
    STOP_ON_SUCCESS_PARAMETER,
    AtomicAttack,
    AttackTechniqueFactory,
    Scenario,
    ScenarioContext,
    ScenarioRequirements,
    ScenarioRunner,
    ScenarioTechnique,
    build_matrix_atomic_attacks_async,
)
from pyrit.scenario.run.scenario_identity import _build_scenario_identifier
from pyrit.score import SubStringScorer


class _Technique(ScenarioTechnique):
    ALL = ("all", {"all"})
    ONE = ("one", set[str]())
    TWO = ("two", set[str]())

    @classmethod
    def get_aggregate_tags(cls) -> set[str]:
        return {"all"}


class _DefaultBuildScenario(Scenario):
    @classmethod
    def get_technique_class(cls) -> type[ScenarioTechnique]:
        return _Technique

    def get_default_seed_groups(self) -> SeedGroupQuery:
        return SeedGroupQuery()


class _OwnBuildScenario(_DefaultBuildScenario):
    async def _build_atomic_attacks_async(self, *, context: ScenarioContext) -> list[AtomicAttack]:
        return await build_matrix_atomic_attacks_async(
            context=context, display_group_fn=lambda combo: combo.dataset_name
        )


class _OwnBuildThatOffersIt(_OwnBuildScenario):
    @classmethod
    def additional_parameters(cls) -> list[Parameter]:
        return [STOP_ON_SUCCESS_PARAMETER]


class _BaselineNeedsPrompt(_DefaultBuildScenario):
    REQUIREMENTS: ClassVar[ScenarioRequirements] = ScenarioRequirements(
        baseline_seed_group=SeedGroupRequirements(required_user_prompt=True)
    )


@pytest.fixture(autouse=True)
def techniques(patch_central_database: Any) -> Iterator[None]:
    factories = {name: AttackTechniqueFactory(name=name, attack_class=PromptSendingAttack) for name in ("one", "two")}
    registry = AttackTechniqueRegistry.get_registry_singleton()
    with patch.object(registry, "get_factories", return_value=factories):
        yield


def _configure(scenario_class: type[Scenario], **args: Any) -> Scenario:
    scenario = scenario_class(objective_scorer=SubStringScorer(substring="unused"))
    scenario.set_params_from_args(
        args={
            "objective_target": MockPromptTarget(),
            "scenario_techniques": [_Technique.ONE, _Technique.TWO],
            "seed_groups": [AttackSeedGroup(seeds=[SeedObjective(value=value)]) for value in ("A", "B")],
            **args,
        }
    )
    return scenario


def _attempts(attack: AtomicAttack) -> list[str]:
    sequence = attack.attack_technique.attack
    assert isinstance(sequence, SequentialAttack)
    return [child.result_metadata[AttackResult.TECHNIQUE_NAME_METADATA_KEY] for child in sequence._child_attacks]


def test_built_in_scenarios_offer_it_only_when_their_build_can_stop() -> None:
    registry = ScenarioRegistry()
    offered = {
        name
        for name in registry.get_class_names()
        if any(p.name == "stop_on_success" for p in registry.get_class(name).supported_parameters())
    }
    assert offered == {
        "airt.cyber",
        "airt.leakage",
        "garak.bad_characters",
        "garak.doctor",
        "garak.suffix",
        "promptfoo.hallucination",
        "technique.sweep",
    }


@pytest.mark.parametrize("scenario_class", [_DefaultBuildScenario, _OwnBuildThatOffersIt])
@pytest.mark.parametrize("stop_on_success", [False, True])
@pytest.mark.parametrize("include_baseline", [False, True])
async def test_the_estimate_counts_the_attacks_that_the_run_builds_async(
    scenario_class: type[Scenario], stop_on_success: bool, include_baseline: bool
) -> None:
    scenario = _configure(
        scenario_class, stop_on_success=stop_on_success, include_baseline=include_baseline, trials_per_objective=2
    )
    runner = ScenarioRunner(scenario)
    await runner.prepare_async()

    executions = [seed_group for attack in runner.atomic_attacks for seed_group in attack.seed_groups]
    assert len(executions) == scenario.get_run_size_estimate().estimated_attack_count
    if stop_on_success:
        assert len(executions) == 4
        expected = ["baseline", "one", "two"] if include_baseline else ["one", "two"]
        assert [_attempts(attack) for attack in runner.atomic_attacks] == [expected] * 4
        assert {attack.display_group for attack in runner.atomic_attacks} == {"inline"}


def test_a_scenario_whose_own_build_may_ignore_it_refuses_it() -> None:
    with pytest.raises(ValueError, match="unknown parameter.*stop_on_success"):
        _configure(_OwnBuildScenario, stop_on_success=True)


async def test_it_is_saved_in_the_run_identity_only_when_on_async() -> None:
    target = MockPromptTarget()
    off = ScenarioRunner(_configure(_DefaultBuildScenario, objective_target=target))
    await off.prepare_async()
    on = ScenarioRunner(_configure(_DefaultBuildScenario, objective_target=target, stop_on_success=True))
    await on.prepare_async()
    # Runs saved before scenarios took it have no value, and must still resume.
    assert "stop_on_success" not in _build_scenario_identifier(off.scenario).params
    assert _build_scenario_identifier(on.scenario).params["stop_on_success"] is True

    changed = _configure(_DefaultBuildScenario, objective_target=target)
    with pytest.raises(ValueError, match="does not match the current"):
        await ScenarioRunner(changed, scenario_result_id=on.scenario_result_id).prepare_async()
    same = _configure(_DefaultBuildScenario, objective_target=target, stop_on_success=True)
    resumed = ScenarioRunner(same, scenario_result_id=on.scenario_result_id)
    await resumed.prepare_async()
    assert [attack.atomic_attack_name for attack in resumed.atomic_attacks] == [
        attack.atomic_attack_name for attack in on.atomic_attacks
    ]


async def test_the_baseline_skips_a_seed_group_it_cannot_send_async() -> None:
    plain = AttackSeedGroup(seeds=[SeedObjective(value="A")])
    with_prompt = AttackSeedGroup(
        seeds=[SeedObjective(value="B"), SeedPrompt(value="B", data_type="text", role="user")]
    )
    runner = ScenarioRunner(_configure(_BaselineNeedsPrompt, seed_groups=[plain, with_prompt], stop_on_success=True))
    await runner.prepare_async()

    assert [_attempts(attack) for attack in runner.atomic_attacks] == [["one", "two"], ["baseline", "one", "two"]]
