"""The CKD-MBD composite against dismech-perturb's exported scenario runs.

Reference: tests/data/dismech_perturb_BIOMD0000000613.json, copied from
dismech exports/model_runs/BIOMD0000000613.json (dismech commit 2521dcf).
"""

import json
from pathlib import Path

import pytest
from process_bigraph import Composite

from mech_vivarium.document import (
    BASE,
    EXTENSION,
    load_dismech_model,
    make_core,
    normal_document,
    run_document,
    scenario_document,
    scenario_overrides,
)

REFERENCE = json.loads((Path(__file__).parent / "data" / "dismech_perturb_BIOMD0000000613.json").read_text())
SCENARIOS = {scenario["id"]: scenario for scenario in REFERENCE["scenarios"]}

# Observables agree to ~0.4%. The gap comes from scheduling, not the solver:
# process-bigraph fires the FGF23->T69 feedback Step once at t=0, while
# dismech-perturb skips feedback on the first interval (verified by re-running
# dismech's loop with feedback at i=0, which reproduces the same offset).
REL_TOL = 0.01


def phenotype_calls(phenotypes):
    return [(p["hp_id"], p["severity"]) for p in phenotypes]


@pytest.fixture(scope="module")
def model():
    return load_dismech_model()


@pytest.fixture(scope="module")
def normal_run(model):
    return run_document(model, normal_document(model))


def test_healthy_baseline_emits_no_phenotypes(normal_run):
    assert normal_run["phenotypes"] == []
    assert normal_run["perturbed"] == pytest.approx(normal_run["healthy"], rel=1e-9)


def test_healthy_baseline_matches_dismech_perturb(normal_run):
    assert normal_run["healthy"] == pytest.approx(REFERENCE["baseline"], rel=REL_TOL)


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_scenario_reproduces_dismech_perturb(model, name):
    expected = SCENARIOS[name]
    result = run_document(model, scenario_document(model, name))
    assert phenotype_calls(result["phenotypes"]) == phenotype_calls(expected["phenotypes"])
    assert result["perturbed"] == pytest.approx(expected["final_values"], rel=REL_TOL)
    assert result["healthy"] == pytest.approx(REFERENCE["baseline"], rel=REL_TOL)


def test_reference_covers_casr_and_low_gfr():
    assert SCENARIOS["CASR_LoF"]["phenotypes"]
    assert {s["dial"] for s in SCENARIOS.values()} == {1.0, 2.0}


def test_scenarios_only_override_the_perturbed_arm(model):
    for scenario in model.config["scenarios"].values():
        for path, _ in scenario_overrides(model, scenario):
            assert path[0] == "perturbed"


def test_gene_effects_route_to_the_owning_process(model):
    casr = scenario_document(model, "CASR_LoF")["perturbed"]
    assert casr[BASE]["config"]["multipliers"] == {"T61": 3.0}
    assert casr["parameters"]["severity_dial"] == 2.0
    klotho = scenario_document(model, "KLOTHO_deficiency")["perturbed"]
    assert klotho[EXTENSION]["config"]["multipliers"] == {"kin_Klotho": 0.2}
    assert klotho[BASE]["config"]["multipliers"] == {}


def test_unknown_param_override_fails(model):
    with pytest.raises(KeyError, match="NotAParameter"):
        scenario_overrides(model, {"param_overrides": {"NotAParameter": 2.0}})


def test_unknown_multiplier_fails_at_composite_build(model):
    document = normal_document(model)
    document["perturbed"][BASE]["config"]["multipliers"] = {"NotAParameter": 2.0}
    with pytest.raises(KeyError, match="NotAParameter"):
        Composite({"state": document}, core=make_core())


def test_base_and_extension_share_stores(model):
    arm = normal_document(model)["healthy"]
    base_out = arm[BASE]["outputs"]
    ext_in = arm[EXTENSION]["inputs"]
    for base_var, ext_var in model.config["coupling"]["base_to_extension"].items():
        assert ext_in[ext_var] == base_out[base_var]
    assert ext_in["GFR_ext"] == arm[BASE]["inputs"]["GFR"]
    assert arm["fgf23_suppression"]["inputs"]["signal"] == arm[EXTENSION]["outputs"]["FGF23"]
    assert arm["fgf23_suppression"]["outputs"]["scale"] == arm[BASE]["inputs"]["T69"]
