"""The copper slice end to end: stores, model, importer, test runner, regression.

Each test works in a copy of the repository's ``library/`` so nothing here writes to
the real record store.
"""

import shutil
from pathlib import Path

import pytest
import yaml

from mech_vivarium import composite, records
from mech_vivarium.dismech_import import evidence_blocks, import_evidence
from mech_vivarium.document import CKD_MBD_DISORDER, SOURCES
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import conflicts, resolve
from mech_vivarium.runner import replay, run_test

REPO = Path(__file__).parent.parent
SPECS = REPO / "examples" / "copper" / "tests"
HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}
INTESTINE, HEPATIC = "copper-intestinal-absorption", "copper-hepatic-systemic"
WILSON = [{"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.05}]
MENKES = [{"component": INTESTINE, "parameter": "ATP7A_activity", "factor": 0.05}]


@pytest.fixture
def root(tmp_path):
    """A library holding the repository's components, assumptions and claims, and no tests."""
    for kind in ("components", "assumptions", "claims"):
        shutil.copytree(REPO / "library" / kind, tmp_path / kind)
    return tmp_path


@pytest.fixture
def components(root):
    return [records.read(root, "components", component_id) for component_id in (INTESTINE, HEPATIC)]


def spec(name):
    return yaml.safe_load((SPECS / f"{name}.yaml").read_text())


# --- record stores ---------------------------------------------------------

def assumption(**overrides):
    return {"id": "assume-x", "claim": "c", "kind": "structural", "context": {}, "applies_to": [],
            "evidence": {"for": [], "against": []}, "alternative": "a", "standing": "s", "created": "2026-12-21",
            **overrides}


def test_store_is_append_only(tmp_path):
    first = records.append(tmp_path, "assumptions", assumption())
    second = records.append(tmp_path, "assumptions", assumption(standing="revised"))
    assert (first["version"], second["version"]) == (1, 2)
    assert records.read(tmp_path, "assumptions", "assume-x", 1)["standing"] == "s"
    assert records.read(tmp_path, "assumptions", "assume-x")["standing"] == "revised"
    with pytest.raises(ValueError, match="next version is 3"):
        records.write(tmp_path, "assumptions", {**first})
    with pytest.raises(ValueError, match="next version is 3"):
        records.write(tmp_path, "assumptions", {**first, "version": 5})


def test_store_rejects_wrong_fields(tmp_path):
    with pytest.raises(ValueError, match="unknown \\['confidence'\\]"):
        records.append(tmp_path, "assumptions", assumption(confidence=0.7))
    incomplete = assumption()
    del incomplete["standing"]
    with pytest.raises(ValueError, match="missing \\['standing'\\]"):
        records.append(tmp_path, "assumptions", incomplete)
    with pytest.raises(ValueError, match="assumption kind"):
        records.append(tmp_path, "assumptions", assumption(kind="hunch"))


def test_every_stored_record_is_valid():
    for kind, (required, optional) in records.FIELDS.items():
        for record in records.latest(REPO / "library", kind):
            assert required <= record.keys() <= required | optional, records.ref(record)


# --- copper model ----------------------------------------------------------

def test_healthy_model_is_at_steady_state(root, components):
    start = composite.run(root, components, duration=1, interval=1)["healthy"]
    end = composite.run(root, components, duration=3650, interval=30)
    assert end["healthy"] == pytest.approx(start, rel=0.01)
    assert end["perturbed"] == pytest.approx(end["healthy"], rel=1e-9)
    assert end["healthy"]["J_absorbed"] == pytest.approx(0.6, rel=0.01)
    assert end["healthy"]["J_biliary"] + end["healthy"]["J_urinary"] == pytest.approx(0.6, rel=0.01)


def test_wilson_and_menkes_are_perturbations_of_one_model(root, components):
    wilson = composite.run(root, components, perturbation=WILSON, duration=3650, interval=30)
    menkes = composite.run(root, components, perturbation=MENKES, duration=180, interval=30)
    assert wilson["healthy"] == pytest.approx(composite.run(root, components, duration=3650, interval=30)["healthy"])
    assert wilson["perturbed"]["Cu_hepatocyte"] > 5 * wilson["healthy"]["Cu_hepatocyte"]
    assert wilson["perturbed"]["J_urinary"] > 2 * wilson["healthy"]["J_urinary"]
    assert wilson["perturbed"]["Cu_enterocyte"] == pytest.approx(wilson["healthy"]["Cu_enterocyte"])
    assert menkes["perturbed"]["Cu_hepatocyte"] < 0.5 * menkes["healthy"]["Cu_hepatocyte"]
    assert menkes["perturbed"]["Cu_plasma_total"] < 0.5 * menkes["healthy"]["Cu_plasma_total"]
    assert menkes["perturbed"]["Cu_enterocyte"] > 2 * menkes["healthy"]["Cu_enterocyte"]


def test_change_applies_to_both_arms_and_composes_with_perturbation(root, components):
    change = [{"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.5}]
    document = composite.build_document(root, components, perturbation=WILSON, change=change)
    assert document["healthy"][HEPATIC]["config"]["multipliers"] == {"ATP7B_activity": 0.5}
    assert document["perturbed"][HEPATIC]["config"]["multipliers"] == {"ATP7B_activity": pytest.approx(0.025)}
    assert document["perturbed"][INTESTINE]["config"]["multipliers"] == {}


def test_dependencies_follow_the_wiring(components):
    assert composite.depends_on(components, "J_absorbed") == [f"{INTESTINE}@v1"]
    assert composite.depends_on(components, "Cu_plasma_Cp") == [f"{HEPATIC}@v1", f"{INTESTINE}@v1"]
    with pytest.raises(KeyError, match="Cu_brain"):
        composite.depends_on(components, "Cu_brain")


def test_unknown_perturbation_target_fails(root, components):
    with pytest.raises(KeyError, match="copper-brain"):
        composite.build_document(root, components, perturbation=[{"component": "copper-brain", "parameter": "x", "factor": 2}])
    with pytest.raises(KeyError, match="ATP7C_activity"):
        composite.run(root, components, perturbation=[{"component": HEPATIC, "parameter": "ATP7C_activity", "factor": 0}])


def test_model_file_must_match_pinned_hash(root, components):
    path = composite.model_path(root, components[1])
    path.write_text(path.read_text().replace("k_bile = 0.057", "k_bile = 0.06"))
    with pytest.raises(ValueError, match="does not match the sha256"):
        composite.model_path(root, components[1])


# --- DisMech import --------------------------------------------------------

def test_import_makes_claims_and_bridging_assumptions(tmp_path):
    written = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN,
                              ["pathophysiology/1/evidence/3", "biochemical/0/evidence/0"])
    claims = {claim["source"]["via"]["path"]: claim for claim in records.latest(tmp_path, "claims")}
    rat = claims["pathophysiology/1/evidence/3"]
    assert rat["statement"] == "Liver repopulation restored biliary copper excretion capacity and lowered liver copper levels."
    assert rat["kind"] == "derived_result"
    assert rat["source"]["reference"] == "PMID:11273771"
    assert rat["about"]["labels"] == ["Impaired Biliary Copper Excretion"]
    assert {"id": "CL:0000182", "label": "hepatocyte"} in rat["context"]["cell_types"]
    assert rat["context"]["disease"]["id"] == "MONDO:0010200"
    assert rat["assumptions"] == written["assumptions"]

    bridge = records.read(tmp_path, "assumptions", rat["assumptions"][0])
    assert bridge["kind"] == "bridging"
    assert "model organism" in bridge["claim"] and "Homo sapiens" in bridge["claim"]

    untyped = claims["biochemical/0/evidence/0"]
    assert untyped["kind"] == "assertion"
    assert untyped["assumptions"] == []
    assert untyped["about"]["presence"] == "Decreased"


def test_import_is_repeatable_and_shares_bridges(tmp_path):
    select = ["pathophysiology/1"]
    first = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, select)
    again = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, select)
    assert again["claims"] == [] and again["assumptions"] == []
    assert sorted(again["skipped"]) == sorted(first["claims"])
    assert len(first["assumptions"]) < len(first["claims"])


def test_import_fails_on_a_selection_that_matches_nothing(tmp_path):
    with pytest.raises(KeyError, match="biochemical/99"):
        import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, ["biochemical/99"])


def test_import_handles_the_whole_ckd_file(tmp_path):
    document = yaml.safe_load(CKD_MBD_DISORDER.read_text())
    sections = sorted({str(path[0]) for path, _, _ in evidence_blocks(document)})
    written = import_evidence(CKD_MBD_DISORDER, "2521dcf", tmp_path, HUMAN, sections)
    blocks = list(evidence_blocks(document))
    assert len(blocks) == 93
    assert 0 < len(written["claims"]) <= len(blocks)
    sources = {claim["context"]["evidence_source"] for claim in records.latest(tmp_path, "claims")}
    assert {"MODEL_ORGANISM", "IN_VITRO", "COMPUTATIONAL", "HUMAN_CLINICAL"} <= sources
    kinds = {assumption["context"]["evidence_source"] for assumption in records.latest(tmp_path, "assumptions")}
    assert kinds == {"MODEL_ORGANISM", "IN_VITRO", "COMPUTATIONAL", "HUMAN_CLINICAL"}


# --- test runner -----------------------------------------------------------

def test_imported_claim_runs_to_a_recorded_outcome(root):
    test = run_test(root, spec("wilson-hepatic-copper"))
    assert test["outcome"] == "agrees"
    assert test["prediction"]["direction"] == "increased"
    assert test["compares"] == {"claim": "claim-dismech-b7b90529f7@v1", "model": [f"{INTESTINE}@v1", f"{HEPATIC}@v1"]}
    assert test["run"]["depends_on"] == [f"{HEPATIC}@v1", f"{INTESTINE}@v1"]
    assert test["run"]["code_version"]["commit"]
    assert test["run"]["packages"]["libroadrunner"]
    assert "assume-bridge-wilson-as-residual-atp7b" in test["assumptions"]
    assert records.read(root, "tests", test["id"]) == test
    assert "&id" not in records.record_path(root, "tests", test["id"], 1).read_text()


def test_model_can_disagree_with_a_claim(root):
    test = run_test(root, spec("wilson-ceruloplasmin"))
    assert test["outcome"] == "disagrees_unresolved"
    assert test["prediction"]["direction"] == "unchanged"
    assert test["observed"]["expected"] == "decreased"


def test_claim_assumptions_carry_into_the_test(root):
    test = run_test(root, spec("wilson-biliary-excretion"))
    claim = records.read(root, "claims", "claim-dismech-9d8856e8ed")
    assert claim["assumptions"] and set(claim["assumptions"]) <= set(test["assumptions"])


def test_uninformative_claim_is_recorded_without_a_run(root):
    test = run_test(root, spec("wilson-hepatic-iron"))
    assert test["outcome"] == "uninformative"
    assert test["prediction"] is None
    assert test["run"]["depends_on"] == []
    assert "no iron" in test["uninformative_because"]


def test_stored_test_replays_from_its_own_inputs(root):
    test = run_test(root, spec("menkes-serum-copper"))
    again = replay(root, test)
    assert again["reproduces"]
    assert again["prediction"] == pytest.approx(test["prediction"])


def test_rerunning_a_spec_adds_a_version_of_the_same_test(root):
    first = run_test(root, spec("menkes-copper-export"))
    second = run_test(root, spec("menkes-copper-export"))
    assert first["id"] == second["id"]
    assert (first["version"], second["version"]) == (1, 2)


def test_bad_specs_fail(root):
    with pytest.raises(ValueError, match="exactly one of"):
        run_test(root, {**spec("wilson-hepatic-iron"), "comparison": spec("wilson-hepatic-copper")["comparison"]})
    with pytest.raises(KeyError, match="assume-nothing"):
        run_test(root, {**spec("wilson-hepatic-copper"), "assumptions": ["assume-nothing"]})
    with pytest.raises(ValueError, match="expected must be one of"):
        bad = spec("wilson-hepatic-copper")
        bad["comparison"]["expected"] = "higher"
        run_test(root, bad)


def test_one_assumption_is_covered_from_both_diseases(root):
    run_test(root, spec("wilson-ceruloplasmin"))
    run_test(root, spec("menkes-ceruloplasmin"))
    view = records.assumption_view(root, "assume-struct-cp-loading-linear")
    outcomes = sorted(entry["outcome"] for entry in view["coverage"])
    assert outcomes == ["agrees", "disagrees_unresolved"]
    assert len(view["dependents"]) == 2


# --- regression ------------------------------------------------------------

@pytest.fixture
def tested(root):
    for name in ("wilson-ceruloplasmin", "wilson-hepatic-copper", "wilson-urinary-copper", "menkes-copper-export",
                 "wilson-hepatic-iron"):
        run_test(root, spec(name))
    return root


def proposal(value):
    return {"id": "proposal-x", "reason": "test", "change": {"component": HEPATIC, "parameter": "k_release", "value": value}}


def by_observable(report):
    return {entry["observable"]: entry["status"] for entry in report["tests"]}


def test_regression_reports_a_newly_agreeing_test(tested):
    report = regress(tested, proposal(0.05))
    assert by_observable(report) == {"Cu_plasma_Cp": "newly_agreeing", "Cu_hepatocyte": "unchanged", "J_urinary": "unchanged"}
    assert report["summary"] == {"unchanged": 2, "newly_disagreeing": 0, "newly_agreeing": 1}
    assert report["change"]["from"] == pytest.approx(0.005)
    assert report["change"]["assumptions"] == ["assume-param-copper-hepatic-systemic-k-release"]


def test_regression_reports_a_newly_disagreeing_test(tested):
    report = regress(tested, proposal(0.0002))
    assert by_observable(report) == {"Cu_plasma_Cp": "unchanged", "Cu_hepatocyte": "unchanged", "J_urinary": "newly_disagreeing"}


def test_regression_skips_tests_that_do_not_depend_on_the_change(tested):
    report = regress(tested, proposal(0.05))
    assert len(report["not_dependent"]) == 2  # the enterocyte-only test and the uninformative one
    upstream = regress(tested, {"id": "proposal-y", "reason": "test",
                                "change": {"component": INTESTINE, "parameter": "f_uptake", "value": 0.3}})
    assert len(upstream["tests"]) == 4 and len(upstream["not_dependent"]) == 1


def test_regression_leaves_stored_tests_alone(tested):
    before = {records.ref(test) for test in records.latest(tested, "tests")}
    regress(tested, proposal(0.05))
    assert {records.ref(test) for test in records.latest(tested, "tests")} == before


def test_regression_refuses_tests_that_no_longer_reproduce(tested):
    test = records.read(tested, "tests", run_test(tested, spec("wilson-ncc"))["id"])
    path = records.record_path(tested, "tests", test["id"], test["version"])
    path.write_text(path.read_text().replace("outcome: agrees", "outcome: disagrees_unresolved"))
    with pytest.raises(RuntimeError, match="no longer reproduces"):
        regress(tested, proposal(0.05))


# --- resolutions -----------------------------------------------------------

def resolution(test, **overrides):
    return {"id": "resolution-x", "tests": [records.ref(test)], "decision": "model_unchanged", "status": "candidate",
            "reason": "r", "assumptions": ["assume-bridge-wilson-as-residual-atp7b"], **overrides}


def test_disagreeing_test_is_an_open_conflict_until_a_resolution_is_accepted(root):
    test = run_test(root, spec("wilson-ceruloplasmin"))
    run_test(root, spec("wilson-hepatic-copper"))
    assert [(c["test"], c["open"], c["resolutions"]) for c in conflicts(root)] == [(records.ref(test), True, [])]

    resolve(root, resolution(test))
    resolve(root, resolution(test, id="resolution-y", assumptions=["assume-struct-cp-loading-linear"]))
    (conflict,) = conflicts(root)
    assert conflict["open"] and len(conflict["resolutions"]) == 2  # competing explanations stay open

    accepted = resolve(root, resolution(test, status="accepted"))
    assert accepted["version"] == 2
    (conflict,) = conflicts(root)
    assert not conflict["open"]
    assert records.read(root, "tests", test["id"]) == test  # the test record is untouched


def test_accepted_explanation_still_covers_a_rerun_test(root):
    test = run_test(root, spec("wilson-ceruloplasmin"))
    resolve(root, resolution(test, status="accepted"))
    rerun = run_test(root, spec("wilson-ceruloplasmin"))
    (conflict,) = conflicts(root)
    assert conflict["test"] == records.ref(rerun) and not conflict["open"]


def test_assumption_view_counts_the_misfits_it_explains(root):
    test = run_test(root, spec("wilson-ceruloplasmin"))
    resolve(root, resolution(test))
    assert records.assumption_view(root, "assume-bridge-wilson-as-residual-atp7b")["explains"] == ["resolution-x@v1"]
    assert records.assumption_view(root, "assume-struct-cp-loading-linear")["explains"] == []


def test_resolution_must_name_what_its_decision_needs(root):
    disagreeing = run_test(root, spec("wilson-ceruloplasmin"))
    agreeing = run_test(root, spec("wilson-hepatic-copper"))
    with pytest.raises(ValueError, match="needs the assumption"):
        resolve(root, resolution(disagreeing, assumptions=[]))
    with pytest.raises(ValueError, match="do not disagree"):
        resolve(root, resolution(agreeing))
    with pytest.raises(KeyError, match="assume-nothing"):
        resolve(root, resolution(disagreeing, assumptions=["assume-nothing"]))
    with pytest.raises(ValueError, match="needs the new component versions"):
        resolve(root, resolution(disagreeing, decision="changes_model"))
    with pytest.raises(ValueError, match="are the versions the tests ran against"):
        resolve(root, resolution(disagreeing, decision="changes_model", new_versions=[f"{HEPATIC}@v1"]))
    with pytest.raises(ValueError, match="decision must be one of"):
        resolve(root, resolution(disagreeing, decision="shrug"))
    with pytest.raises(ValueError, match="status must be one of"):
        resolve(root, resolution(disagreeing, status="final"))
    assert records.latest(root, "resolutions") == []
