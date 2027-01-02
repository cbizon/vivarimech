"""The copper slice end to end: stores, model, importer, test runner, regression.

Each test works in a copy of the repository's ``library/`` so nothing here writes to
the real record store.
"""

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from mech_vivarium import biomodels_import, composite, layout, llm, migrate, modules, passages, pubmed, records, site, worker
from mech_vivarium.changes import accept, stale_tests, sync_parameter_assumptions
from mech_vivarium.dismech_import import evidence_blocks, import_evidence
from mech_vivarium.document import CKD_MBD_DISORDER, SOURCES
from mech_vivarium import compare
from mech_vivarium.queue import queue, state_markdown
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import conflicts, resolve
from mech_vivarium.runner import coarsely_coupled, fold_duplicates, identity, refine_coupling, replay, run_test

REPO = Path(__file__).parent.parent
# Specs as they were when the snapshot was taken. The examples in the repository follow the model
# as it changes; these stay with the snapshot they are run against.
SPECS = REPO / "tests" / "specs"
HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}
INTESTINE, HEPATIC = "copper-intestinal-absorption", "copper-hepatic-systemic"
WILSON = [{"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.05}]
MENKES = [{"component": INTESTINE, "parameter": "ATP7A_activity", "factor": 0.05}]


# The library keeps changing as work is done on it, so the tests run against it as it
# stood at one commit: both copper components at v1, the two hepatic alternatives, the
# DisMech claims, and no tests.
LIBRARY_SNAPSHOT = "e61d0a7"


@pytest.fixture(scope="session")
def snapshot(tmp_path_factory):
    directory = tmp_path_factory.mktemp("snapshot")
    paths = [f"library/{kind}" for kind in ("components", "assumptions", "claims")]
    archive = subprocess.run(["git", "-C", str(REPO), "archive", LIBRARY_SNAPSHOT, *paths], check=True, capture_output=True)
    subprocess.run(["tar", "-x", "-C", str(directory)], input=archive.stdout, check=True)
    return directory / "library"


@pytest.fixture
def root(tmp_path, snapshot):
    """A library holding the snapshot's components, assumptions and claims, and no tests."""
    shutil.copytree(snapshot, tmp_path, dirs_exist_ok=True)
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

def test_import_makes_passages_and_bridging_assumptions(tmp_path):
    written = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN,
                              ["pathophysiology/1/evidence/3", "biochemical/0/evidence/0"])
    by_path = {p["attachments"][0]["path"]: p for p in records.latest(tmp_path, "passages")}
    rat = by_path["pathophysiology/1/evidence/3"]
    assert rat["text"] == "Liver repopulation restored biliary copper excretion capacity and lowered liver copper levels."
    assert rat["source"] == {"reference": "PMID:11273771", "title": rat["source"]["title"]}
    (cited,) = rat["attachments"]
    assert cited["about"]["labels"] == ["Impaired Biliary Copper Excretion"] and cited["evidence_source"] == "MODEL_ORGANISM"
    assert {"id": "CL:0000182", "label": "hepatocyte"} in rat["context"]["cell_types"]
    assert rat["context"]["disease"]["id"] == "MONDO:0010200"
    assert rat["assumptions"] == written["assumptions"]
    assert records.latest(tmp_path, "claims") == []  # a passage is not a claim until it is split

    bridge = records.read(tmp_path, "assumptions", rat["assumptions"][0])
    assert bridge["kind"] == "bridging"
    assert "model organism" in bridge["claim"] and "Homo sapiens" in bridge["claim"]

    untyped = by_path["biochemical/0/evidence/0"]
    assert untyped["assumptions"] == [] and untyped["attachments"][0]["about"]["presence"] == "Decreased"


def test_one_quote_cited_from_several_nodes_is_one_passage(tmp_path):
    written = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, ["biochemical"])
    sentence = next(p for p in records.latest(tmp_path, "passages") if p["text"].startswith("The diagnosis of WD"))
    cited_for = [a["about"]["labels"][0] for a in sentence["attachments"]]
    assert sorted(set(cited_for)) == ["24-Hour Urinary Copper", "Ceruloplasmin", "Hepatic Copper"] and len(cited_for) == 6
    assert sentence["version"] == 6 and sentence["id"] in written["passages"] and sentence["id"] in written["updated"]


def test_import_is_repeatable_and_shares_bridges(tmp_path):
    select = ["pathophysiology/1"]
    first = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, select)
    count = len(records.latest(tmp_path, "passages"))
    again = import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, select)
    assert again["passages"] == [] and again["updated"] == [] and again["assumptions"] == []
    assert sorted(again["skipped"]) == sorted(set(first["passages"]) | set(first["updated"]))
    assert len(records.latest(tmp_path, "passages")) == count
    assert len(first["assumptions"]) < count


def test_import_fails_on_a_selection_that_matches_nothing(tmp_path):
    with pytest.raises(KeyError, match="biochemical/99"):
        import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, ["biochemical/99"])


def test_import_handles_the_whole_ckd_file(tmp_path):
    document = yaml.safe_load(CKD_MBD_DISORDER.read_text())
    sections = sorted({str(path[0]) for path, _, _ in evidence_blocks(document)})
    import_evidence(CKD_MBD_DISORDER, "2521dcf", tmp_path, HUMAN, sections)
    blocks = list(evidence_blocks(document))
    stored = records.latest(tmp_path, "passages")
    assert len(blocks) == 93
    assert 0 < len(stored) <= len(blocks) == sum(len(p["attachments"]) for p in stored)
    sources = {a["evidence_source"] for p in stored for a in p["attachments"]}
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
    assert {k: report["summary"][k] for k in ("unchanged", "newly_disagreeing", "newly_agreeing")} == {"unchanged": 2, "newly_disagreeing": 0, "newly_agreeing": 1}
    assert report["summary"]["of_the_model"] == {"unchanged": 2, "newly_disagreeing": 0, "newly_agreeing": 1}
    (change,) = report["changes"]
    assert change["from"] == pytest.approx(0.005)
    assert change["assumptions"] == ["assume-param-copper-hepatic-systemic-k-release"]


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


# --- range comparisons -----------------------------------------------------

def ranged(name, **comparison):
    changed = spec(name)
    changed["comparison"] = {"observable": changed["comparison"]["observable"], "reading": "r", **comparison}
    return changed


def test_ratio_range_comparison(root):
    inside = run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=5, high=50))
    outside = run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=2, high=5))
    assert (inside["outcome"], outside["outcome"]) == ("agrees", "disagrees_unresolved")
    assert inside["id"] != outside["id"] != run_test(root, spec("wilson-hepatic-copper"))["id"]
    assert inside["method"] == {"kind": "ratio_range", "low": 5, "high": 50, "description": inside["method"]["description"]}
    assert inside["observed"]["expected"] == {"low": 5, "high": 50}


def test_value_range_comparison_reads_one_arm(root):
    healthy = run_test(root, ranged("wilson-hepatic-copper", kind="value_range", arm="healthy", low=5, high=15))
    perturbed = run_test(root, ranged("wilson-hepatic-copper", kind="value_range", arm="perturbed", low=5, high=15))
    assert (healthy["outcome"], perturbed["outcome"]) == ("agrees", "disagrees_unresolved")
    with pytest.raises(ValueError, match="unknown comparison kind"):
        run_test(root, ranged("wilson-hepatic-copper", kind="vibes", low=1, high=2))
    with pytest.raises(ValueError, match="above high"):
        run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=9, high=2))


def test_a_history_runs_first_and_held_back_settings_start_when_it_ends(root):
    """A test may give its people a past; a setting marked after_history is applied when the past ends."""
    plain = spec("wilson-hepatic-copper")  # ATP7B at 5% for 3650 days
    year = dict(plain, conditions={**plain["conditions"], "duration_days": 365})
    # The disease through nine years of history and one more year: the same ten years.
    through = dict(plain, conditions={**plain["conditions"], "history_days": 3285, "duration_days": 365})
    # The disease held back until a ten-year healthy history is over: one year of disease.
    held = dict(year, conditions={**year["conditions"], "history_days": 3650,
                                  "perturbation": [{**plain["conditions"]["perturbation"][0], "after_history": True}]})
    ratio = {name: run_test(root, s)["prediction"]["ratio"] for name, s in
             {"plain": plain, "year": year, "through": through, "held": held}.items()}
    assert ratio["through"] == pytest.approx(ratio["plain"], rel=0.01)
    assert ratio["held"] == pytest.approx(ratio["year"], rel=0.01)
    assert ratio["year"] < 0.8 * ratio["plain"]  # the two cases are far enough apart to tell
    assert len({identity("c", s) for s in (plain, year, through, held)}) == 4
    with pytest.raises(ValueError, match="no history"):
        run_test(root, dict(year, conditions={**year["conditions"], "perturbation": held["conditions"]["perturbation"]}))


# --- runs in several periods -------------------------------------------------

def decaying(tmp_path):
    """A library of one component: a pool that only empties, at k per day, with a slower second pool beside it."""
    text = ("model decay()\n  compartment c = 1; species A in c; species B in c; A = 1; B = 1; k = 0.5; m = 0.1;\n"
            "  loss: A -> ; k * A;\n  slow: B -> ; m * B;\nend\n")
    directory = records.record_path(tmp_path, "components", "decay", 1).parent
    directory.mkdir(parents=True)
    (directory / "v1.ant").write_text(text)
    return records.append(tmp_path, "components", {
        "id": "decay", "name": "Decay", "description": "A pool that empties.", "inputs": [],
        "model": {"file": "v1.ant", "format": "antimony", "sha256": hashlib.sha256(text.encode()).hexdigest()},
        "outputs": [{"name": name, "units": "amount", "description": "What is left."} for name in ("A", "B")],
        "parameters": [{"name": "k", "units": "1/day", "basis": "Made up."}, {"name": "m", "units": "1/day", "basis": "Made up."}],
        "context": {}, "created": "2026-12-28"})


def test_a_period_has_its_own_settings_and_they_end_with_it(tmp_path):
    """Three periods: a setting made in the second is in force there and nowhere else; the first arm has none."""
    import math
    component = decaying(tmp_path)
    faster = [{"component": "decay", "parameter": "k", "factor": 4.0}]
    periods = [{"days": 1.0, "interval_days": 0.1}, {"days": 1.0, "interval_days": 0.05, "perturbation": faster}, {"days": 2.0, "interval_days": 0.5}]
    arms = composite.run(tmp_path, [component], periods=periods)
    assert arms["healthy"]["A"] == pytest.approx(math.exp(-0.5 * 4), rel=1e-3)
    assert arms["perturbed"]["A"] == pytest.approx(math.exp(-0.5 * (1 + 4 + 2)), rel=1e-3)  # left on, it would be 1 + 4 + 8
    # The same setting in two periods running is the setting held, not applied twice; one made at the top holds throughout.
    twice = composite.run(tmp_path, [component], periods=[{**period, "perturbation": faster} for period in periods])
    held = composite.run(tmp_path, [component], perturbation=faster, periods=[{k: v for k, v in period.items() if k != "perturbation"} for period in periods])
    assert twice["perturbed"]["A"] == pytest.approx(math.exp(-0.5 * 4 * 4), rel=1e-3) and held["perturbed"] == pytest.approx(twice["perturbed"], rel=1e-9)
    # A period's value replaces a setting made at the top for as long as the period lasts; its factor multiplies it.
    over = composite.run(tmp_path, [component], perturbation=faster, periods=[
        {"days": 1.0, "interval_days": 0.1, "perturbation": [{"component": "decay", "parameter": "k", "value": 0.25}]},
        {"days": 1.0, "interval_days": 0.1, "perturbation": [{"component": "decay", "parameter": "k", "factor": 0.5}]}])
    assert over["perturbed"]["A"] == pytest.approx(math.exp(-0.25 - 0.5 * 4 * 0.5), rel=1e-3)


def test_a_second_dose_is_a_pool_set_when_its_period_starts(tmp_path):
    """A dose, a washout and a second dose: a period may set the amount in a pool, once, when it starts."""
    import math
    component = decaying(tmp_path)
    dose = [{"component": "decay", "parameter": "A", "value": 1.0}]
    periods = [{"days": 2.0, "interval_days": 0.1}, {"days": 4.0, "interval_days": 0.5}, {"days": 2.0, "interval_days": 0.1, "perturbation": dose}]
    arms = composite.run(tmp_path, [component], periods=periods)
    assert arms["perturbed"]["A"] == pytest.approx(math.exp(-0.5 * 2), rel=1e-3) and arms["healthy"]["A"] == pytest.approx(math.exp(-0.5 * 8), rel=1e-3)
    assert [arms[arm]["B"] for arm in ("perturbed", "healthy")] == pytest.approx([math.exp(-0.1 * 8)] * 2, rel=1e-3)  # the other pool is left alone
    # Given in the first period it is there from the start, and what is read at time zero's first step shows it.
    early = composite.run(tmp_path, [component], periods=[{"days": 1.0, "interval_days": 0.1, "perturbation": [{**dose[0], "value": 3.0}]}])
    assert early["perturbed"]["A"] == pytest.approx(3 * math.exp(-0.5), rel=1e-3)
    with pytest.raises(KeyError, match="not a parameter or a species"):
        composite.run(tmp_path, [component], periods=[{"days": 1.0, "interval_days": 0.1, "perturbation": [{**dose[0], "parameter": "nothing"}]}])


def test_a_run_in_periods_is_read_at_stated_times(tmp_path):
    import math
    component = decaying(tmp_path)
    faster = [{"component": "decay", "parameter": "k", "factor": 4.0}]
    periods = [{"days": 1.0, "interval_days": 0.1}, {"days": 1.0, "interval_days": 0.05, "perturbation": faster}, {"days": 2.0, "interval_days": 0.5}]
    whole = composite.run(tmp_path, [component], periods=periods)
    late, early, boundary, end = composite.run(tmp_path, [component], periods=periods, read_at=[2.5, 0.3, 1.0, 4.0])
    assert [reading["perturbed"]["A"] for reading in (early, boundary, late)] == pytest.approx(
        [math.exp(-0.15), math.exp(-0.5), math.exp(-0.5 * (1 + 4 + 0.5))], rel=1e-3)
    assert all(end[arm] == pytest.approx(whole[arm], rel=1e-9) for arm in end)  # stopping to read on the way changes nothing
    for times, problem in (([0.33], "end of a coupling interval"), ([2.25], "end of a coupling interval"), ([4.5], "periods end at 4"), ([0.0], "end of a coupling interval")):
        with pytest.raises(ValueError, match=problem):
            composite.run(tmp_path, [component], periods=periods, read_at=times)
    for bad, problem in (([], "at least one period"), ([{"days": 1.0}], "with days and interval_days"), ([{"days": 1.0, "interval_days": 0.3}], "whole number"),
                         ([{"days": 1.0, "interval_days": 0.1, "dose": 1}], "with days and interval_days"), ([{"days": -1.0, "interval_days": 0.1}], "must be positive"),
                         ([{"days": 1.0, "interval_days": 0.1, "perturbation": [{**faster[0], "after_history": True}]}], "after_history does not apply")):
        with pytest.raises(ValueError, match=problem):
            composite.run(tmp_path, [component], periods=bad)
    with pytest.raises(ValueError, match="state the history as the first period"):
        composite.run(tmp_path, [component], periods=periods, history=(10.0, 1.0))
    with pytest.raises(ValueError, match="read_at is for a run in periods"):
        composite.run(tmp_path, [component], duration=1.0, interval=0.1, read_at=[0.5])


def test_a_history_is_the_first_of_two_periods(root, components):
    """A history with settings held back and the same thing written as two periods are one run, to the last digit."""
    held = {"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.05}
    slower = [{"component": HEPATIC, "parameter": "k_urine", "factor": 0.5}]
    old = composite.run(root, components, perturbation=[*slower, {**held, "after_history": True}], duration=365.0, interval=5.0, history=(3650.0, 25.0))
    new = composite.run(root, components, perturbation=slower, periods=[{"days": 3650.0, "interval_days": 25.0},
                                                                        {"days": 365.0, "interval_days": 5.0, "perturbation": [held]}])
    assert new == old


def test_a_test_can_be_stated_in_periods(root):
    """A treatment started after years of disease and later stopped, each arm read at its own time."""
    plain = spec("wilson-hepatic-copper")  # ATP7B at 5% for 3650 days; reads hepatocyte copper
    excreting = [{"component": HEPATIC, "parameter": "k_urine", "factor": 30.0}]
    periods = [{"days": 3650, "interval_days": 25}, {"days": 730, "interval_days": 5, "perturbation": excreting, "reference": excreting},
               {"days": 3650, "interval_days": 25}]

    def stated(**conditions):
        return dict(plain, conditions={"perturbation": plain["conditions"]["perturbation"], "reference": plain["conditions"]["perturbation"],
                                       "periods": periods, **conditions})

    # Both arms are patients. The second is read as treatment ends, the first before it began.
    treated = run_test(root, dict(stated(read_at_days=4380, reference_read_at_days=3650),
                                  comparison={**plain["comparison"], "expected": "decreased"}))
    assert treated["outcome"] == "agrees" and treated["prediction"]["ratio"] < 0.9
    # Read ten years after it was stopped, against the same patient then: the treatment is no longer in force.
    stopped = run_test(root, dict(stated(), comparison={**plain["comparison"], "expected": "unchanged"}))
    assert stopped["prediction"]["ratio"] == pytest.approx(1.0, abs=1e-9)
    relapsed = run_test(root, dict(stated(reference_read_at_days=3650), comparison={**plain["comparison"], "expected": "unchanged"}))
    assert relapsed["outcome"] == "agrees" and relapsed["prediction"]["ratio"] != 1.0
    assert len({treated["id"], stopped["id"], relapsed["id"], run_test(root, plain)["id"]}) == 4
    assert all(replay(root, test)["prediction"] == test["prediction"] for test in (treated, stopped, relapsed))
    assert coarsely_coupled(root) == []
    assert identity("c", plain) == identity("c", dict(plain, conditions={**plain["conditions"], "periods": None}))  # older tests keep theirs

    for conditions, problem in (({"duration_days": 3650}, "do not also have"), ({"history_days": 365}, "do not also have"),
                                ({"read_at_days": 3662}, "end of a coupling interval"), ({"reference_read_at_days": 9000}, "periods end at")):
        with pytest.raises(ValueError, match=problem):
            run_test(root, stated(**conditions))
    with pytest.raises(ValueError, match="stated as periods"):
        run_test(root, dict(plain, conditions={**plain["conditions"], "read_at_days": 365}))
    with pytest.raises(ValueError, match="at least 40 are needed"):
        run_test(root, dict(plain, conditions={"perturbation": plain["conditions"]["perturbation"], "periods": [{"days": 3650, "interval_days": 365}]}))


def test_a_swap_carries_a_period_s_settings_across(root):
    periods = [{"days": 1825, "interval_days": 25}, {"days": 1825, "interval_days": 25, "perturbation": [{"component": HEPATIC, "parameter": "k_urine", "factor": 3.0}]}]
    plain = spec("wilson-hepatic-copper")
    test = run_test(root, dict(plain, conditions={"perturbation": plain["conditions"]["perturbation"], "periods": periods}))
    report = regress(root, swap(SATURABLE))
    (entry,) = [entry for entry in report["tests"] if entry["test"] == records.ref(test)]
    assert entry["after"]["value"] == pytest.approx(entry["before"]["value"], rel=0.05)


def test_a_pool_that_empties_completely_does_not_stall_the_run(tmp_path):
    """With nothing flowing in, a pool decays until its amount underflows; the process calls it empty before that."""
    import antimony
    from mech_vivarium.roadrunner_process import RoadRunnerProcess
    from mech_vivarium.composite import make_core
    model = tmp_path / "decay.ant"
    model.write_text("model decay()\n  compartment c = 1; species A in c; A = 1; k = 1;\n  loss: A -> ; k * A;\nend\n")
    process = RoadRunnerProcess({"model_path": str(model), "set_inputs": [], "scale_inputs": [], "observe": ["A"], "settings": {}, "multipliers": {}, "integrator": {}}, core=make_core())
    # Three time constants a step, so the solver follows the pool all the way down; 900 in all. Without the floor
    # the amount reaches about 1e-300 after 690 and the solver fails.
    values = [process.update({}, 3.0)["A"] for _ in range(300)]
    assert values[0] == pytest.approx(0.0498, rel=0.01) and values[-1] == 0.0


# --- alternatives and joint changes ----------------------------------------

SATURABLE, LIMITED = f"{HEPATIC}-saturable-cp", f"{HEPATIC}-limited-storage"


def swap(alternative, proposal_id="proposal-swap"):
    return {"id": proposal_id, "reason": "test", "changes": [{"replace": HEPATIC, "with": alternative}]}


def test_alternatives_match_the_base_component_in_health(root):
    intestine = records.read(root, "components", INTESTINE)
    base = composite.run(root, [intestine, records.read(root, "components", HEPATIC)], duration=365, interval=30)
    for alternative in (SATURABLE, LIMITED):
        other = composite.run(root, [intestine, records.read(root, "components", alternative)], duration=365, interval=30)
        assert other["healthy"] == pytest.approx(base["healthy"], rel=0.02)


def test_regression_over_a_component_swap(tested):
    report = regress(tested, swap(SATURABLE))
    assert by_observable(report) == {"Cu_plasma_Cp": "newly_agreeing", "Cu_hepatocyte": "unchanged", "J_urinary": "unchanged"}
    assert report["changes"] == [{"replace": f"{HEPATIC}@v1", "with": f"{SATURABLE}@v1",
                                  "assumptions": ["assume-struct-cp-loading-linear"]}]
    with pytest.raises(ValueError, match="not recorded as an alternative"):
        regress(tested, swap(INTESTINE))


def test_a_swap_carries_the_reference_arm_settings_across(root):
    """Settings of the first arm that name the replaced component follow it, as the compared arm's do."""
    treated = spec("wilson-hepatic-copper")
    treated["conditions"]["reference"] = [{"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.5}]
    run_test(root, treated)
    report = regress(root, swap(SATURABLE))
    assert by_observable(report) == {"Cu_hepatocyte": "unchanged"}
    swapped = compare.swapped_spec(treated, HEPATIC, SATURABLE)
    assert {s["component"] for arm in ("perturbation", "reference") for s in swapped["conditions"][arm]} == {SATURABLE}


def test_changes_in_one_proposal_are_evaluated_together(tested):
    release = {"component": HEPATIC, "parameter": "k_release", "value": 0.0002}
    alone = regress(tested, {"id": "p-release", "reason": "test", "changes": [release]})
    joint = regress(tested, {"id": "p-joint", "reason": "test", "changes": [{"replace": HEPATIC, "with": SATURABLE}, release]})
    assert by_observable(alone)["Cu_plasma_Cp"] == "unchanged"
    assert by_observable(joint) == {"Cu_plasma_Cp": "newly_agreeing", "Cu_hepatocyte": "unchanged", "J_urinary": "newly_disagreeing"}
    gone = {"component": HEPATIC, "parameter": "k_Cp_load", "value": 0.05}
    with pytest.raises(KeyError, match="k_Cp_load"):  # sound alone, incompatible with the swap
        regress(tested, {"id": "p-clash", "reason": "test", "changes": [{"replace": HEPATIC, "with": SATURABLE}, gone]})


# --- accepting a change ----------------------------------------------------

def test_a_parameter_change_keeps_every_digit_of_its_value(tested):
    """A value with more than six significant digits is written in full; it used to be cut and then fail its own check."""
    value = 0.0051589006245628119  # seventeen digits: more than the model loader keeps
    accept(tested, proposal(value))
    component = records.read(tested, "components", HEPATIC)
    assert composite.parameter_value(tested, component, "k_release") == pytest.approx(value, rel=1e-12)
    assert f"k_release = {value!r};" in composite.model_text(tested, component)
    assert not stale_tests(tested)


def test_accepting_a_parameter_change_writes_versions_and_reconciles(tested):
    old = {test["id"]: test for test in records.latest(tested, "tests")}
    change = accept(tested, proposal(0.05))
    component = records.read(tested, "components", HEPATIC)
    assert change["new_versions"] == [f"{HEPATIC}@v2"] and component["version"] == 2
    assert composite.parameter_value(tested, component, "k_release") == 0.05
    assert composite.parameter_value(tested, records.read(tested, "components", HEPATIC, 1), "k_release") == 0.005
    assert "proposal-x" in next(p for p in component["parameters"] if p["name"] == "k_release")["basis"]

    assumption = records.read(tested, "assumptions", "assume-param-copper-hepatic-systemic-k-release")
    assert assumption["version"] == 2 and assumption["parameter"]["value"] == 0.05
    assert change["assumptions"] == ["assume-param-copper-hepatic-systemic-k-release@v2"]

    assert len(change["reconciled"]) == 3 and all(entry["as_regression_predicted"] for entry in change["reconciled"])
    outcomes = {entry["before"]: (entry["outcome_before"], entry["outcome_after"]) for entry in change["reconciled"]}
    assert ("disagrees_unresolved", "agrees") in outcomes.values()
    for test in records.latest(tested, "tests"):
        # The test record is not rewritten: what the test is has not changed. Read now, it carries the result under
        # the new version; read as stored, it is what it was.
        assert test["version"] == 1 and records.read(tested, "tests", test["id"], as_stored=True) == old[test["id"]]
        if HEPATIC in str(test["run"]["depends_on"]):
            assert f"{HEPATIC}@v2" in test["run"]["depends_on"] and f"{HEPATIC}@v2" in test["compares"]["model"]
        else:
            assert test == old[test["id"]]
    assert not list((tested / "tests").glob("*/v2.yaml"))
    assert stale_tests(tested) == [] and conflicts(tested) == []


def test_a_result_is_derived_and_never_read_stale(tested):
    """After a change a test's result is kept beside the records; without it the test cannot be read as current."""
    from mech_vivarium.changes import reconcile
    accept(tested, proposal(0.05))
    moved = [test for test in records.latest(tested, "tests") if f"{HEPATIC}@v2" in test["run"]["depends_on"]]
    assert len(moved) == 3
    kept = {test["id"]: records.result_path(tested, test["id"]) for test in moved}
    assert all(path.exists() for path in kept.values())
    assert not (tested / "tests" / records.RESULTS).exists()  # results are not records

    shutil.rmtree(tested / records.RESULTS)  # as in a fresh clone: results are not in version control
    assert len(stale_tests(tested)) == 3
    with pytest.raises(records.StaleResult, match="mech reconcile"):
        records.read(tested, "tests", moved[0]["id"])
    assert records.read(tested, "tests", moved[0]["id"], as_stored=True)["run"]["depends_on"] != moved[0]["run"]["depends_on"]
    again = reconcile(tested)
    assert len(again) == 3 and all(entry["before"] == entry["after"] for entry in again)
    for test in moved:
        rederived = records.read(tested, "tests", test["id"])
        assert rederived["prediction"] == pytest.approx(test["prediction"]) and rederived["outcome"] == test["outcome"]
    assert stale_tests(tested) == []


def test_old_test_versions_still_replay_after_a_change(tested):
    before = [test for test in records.latest(tested, "tests") if test["prediction"]]
    accept(tested, proposal(0.05))
    for test in before:
        assert replay(tested, test)["prediction"] == pytest.approx(test["prediction"])


def test_accepting_a_swap_moves_assumptions(tested):
    change = accept(tested, swap(SATURABLE))
    component = records.read(tested, "components", HEPATIC)
    assert component["version"] == 2 and {p["name"] for p in component["parameters"]} >= {"Vmax_Cp_load", "K_Cp_load"}
    assert composite.model_path(tested, component).read_text() == \
        composite.model_path(tested, records.read(tested, "components", SATURABLE)).read_text()

    def applies(assumption_id):
        return records.read(tested, "assumptions", assumption_id)["applies_to"]

    assert applies("assume-struct-cp-loading-linear") == []
    assert applies("assume-struct-cp-loading-saturable") == [HEPATIC, SATURABLE]
    assert applies("assume-struct-no-hepatocyte-injury") == [HEPATIC]
    assert applies("assume-param-copper-hepatic-systemic-k-cp-load") == []
    assert applies("assume-param-copper-hepatic-systemic-vmax-cp-load") == [HEPATIC]
    assert all(entry["as_regression_predicted"] for entry in change["reconciled"])
    assert conflicts(tested) == []


def test_adoption_keeps_the_description_and_adds_to_it(root):
    """Each adoption leaves what the component said and adds a section; a second adoption extends the first's result."""
    before = records.read(root, "components", HEPATIC)
    saturable, limited = (records.read(root, "components", alternative) for alternative in (SATURABLE, LIMITED))
    accept(root, swap(SATURABLE))
    first = records.read(root, "components", HEPATIC)
    assert first["description"].startswith(before["description"].rstrip() + "\n\nFrom v2. Changed by proposal-swap on ")
    assert first["description"].endswith(f"Model taken from {SATURABLE}@v1.\n{saturable['description'].strip()}")
    accept(root, swap(LIMITED, "proposal-second"))
    second = records.read(root, "components", HEPATIC)
    assert second["description"].startswith(first["description"] + "\n\nFrom v3. Changed by proposal-second on ")
    assert second["description"].endswith(f"Model taken from {LIMITED}@v1.\n{limited['description'].strip()}")
    assert [second["description"].count(text) for text in (before["description"].rstrip(), saturable["description"].strip())] == [1, 1]


def test_adoption_keeps_a_basis_the_alternative_does_not_restate(root):
    """A basis corrected on the base after the alternative was written is not lost; one the alternative restates is its own."""
    alternative = records.read(root, "components", SATURABLE)
    shared = [p["name"] for p in alternative["parameters"] if p in records.read(root, "components", HEPATIC)["parameters"]]
    corrected, restated, moved = shared[:3]
    amend(root, {"reason": "A review found the bases misstated.", "components": [
        {"id": HEPATIC, "bases": {name: f"Corrected basis of {name}." for name in (corrected, restated, moved)}}]})
    # The alternative says something of its own about one parameter, and gives another a value the base does not have.
    text = composite.model_text(root, alternative)
    value = composite.parameter_value(root, alternative, moved)
    pattern = re.compile(rf"^(\s*{moved}\s*=\s*)([^;]+)(;)", re.MULTILINE)
    assert len(pattern.findall(text)) == 1
    directory = records.record_path(root, "components", SATURABLE, 2).parent
    (directory / "v2.ant").write_text(pattern.sub(rf"\g<1>{value * 1.0001!r}\g<3>", text))
    records.append(root, "components", {**alternative, "model": {**alternative["model"], "file": "v2.ant",
        "sha256": hashlib.sha256((directory / "v2.ant").read_bytes()).hexdigest()}, "parameters": [
        {**p, "basis": "The alternative's own basis."} if p["name"] == restated else p for p in alternative["parameters"]]})
    accept(root, swap(SATURABLE))
    bases = {p["name"]: p["basis"] for p in records.read(root, "components", HEPATIC)["parameters"]}
    assert bases[corrected] == f"Corrected basis of {corrected}."
    assert bases[restated] == "The alternative's own basis."
    # The corrected basis describes a value this model does not carry, so the alternative's entry stands.
    assert bases[moved] == next(p["basis"] for p in alternative["parameters"] if p["name"] == moved)


def test_accept_refuses_while_tests_are_stale(tested):
    component = records.read(tested, "components", HEPATIC)
    records.append(tested, "components", component)  # a new version nobody reconciled
    assert len(stale_tests(tested)) == 3
    with pytest.raises(RuntimeError, match="stale tests"):
        accept(tested, proposal(0.05))


def test_parameter_assumptions_are_already_in_sync(root):
    assert sync_parameter_assumptions(root, HEPATIC) == []


# --- work queue ------------------------------------------------------------

def test_queue_orders_work_by_category(tested):
    items = queue(tested)
    assert [item["category"] for item in items] == sorted(item["category"] for item in items)
    assert items[0]["kind"] == "conflict" and items[0]["target"].startswith("test-")
    kinds = {}
    for item in items:
        kinds.setdefault(item["category"], set()).add(item["kind"])
    assert kinds == {1: {"conflict"}, 2: {"assumption"}, 3: {"alternative"}, 4: {"claim"}, 5: {"claim", "gap"}}
    untested = [item for item in items if item["kind"] == "claim"]
    assert len(untested) == len(records.latest(tested, "claims")) - 5
    assert {item["target"] for item in items if item["category"] == 3} == {f"{SATURABLE}@v1", f"{LIMITED}@v1"}


def test_heavily_used_untested_assumptions_rank_first_within_their_category(tested):
    assumptions = [item for item in queue(tested) if item["kind"] == "assumption"]
    scores = [item["score"] for item in assumptions]
    assert scores == sorted(scores, reverse=True)
    tested_ids = {a for test in records.latest(tested, "tests") for a in test["assumptions"]}
    assert assumptions[0]["target"].rpartition("@v")[0] not in tested_ids


def test_alternative_leaves_the_queue_once_it_is_compared_with_the_model(tested):
    saturable = records.read(tested, "components", SATURABLE)
    assert {item["target"] for item in queue(tested) if item["category"] == 3} == {f"{SATURABLE}@v1", f"{LIMITED}@v1"}
    compare.compare(tested, saturable)
    assert [entry["claim"] for entry in compare.separating(tested, saturable)] == ["claim-dismech-1a7f417f1f@v1"]
    assert {item["target"] for item in queue(tested) if item["category"] == 3} == {f"{LIMITED}@v1"}


def test_state_view_names_the_open_conflict(tested):
    text = state_markdown(tested)
    assert "## Open conflicts" in text and "Cu_plasma_Cp expected decreased" in text
    assert f"`{SATURABLE}@v1` (alternative to {HEPATIC})" in text


# --- BioModels import ------------------------------------------------------

PETERSON = SOURCES / "model.xml"  # BIOMD0000000613, already vendored for the CKD-MBD prototype


def test_biomodels_entry_becomes_a_component_and_claims(tmp_path):
    written = biomodels_import.import_model(PETERSON, "BIOMD0000000613", tmp_path, HUMAN, ["reactions", "parameters"])
    component = records.read(tmp_path, "components", "biomodels-biomd0000000613")
    assert written["components"] == [component["id"]]
    assert component["source"]["id"] == "BIOMD0000000613" and component["source"]["publications"] == ["PMID:19732857"]
    assert component["context"]["species"] == {"id": "NCBITaxon:9606", "label": None}
    assert composite.model_path(tmp_path, component).read_bytes() == PETERSON.read_bytes()

    claims = records.latest(tmp_path, "claims")
    reactions = [claim for claim in claims if claim["about"]["section"] == "reactions"]
    parameters = [claim for claim in claims if claim["about"]["section"] == "parameters"]
    assert len(reactions) == 58 and len(parameters) == len(component["parameters"]) > 100
    assert {claim["kind"] for claim in claims} == {"assertion"} and {claim["depth"] for claim in claims} == {-1}
    assert {tuple(claim["assumptions"]) for claim in claims} == {("assume-bridge-computational-biomd0000000613",)}
    assert all(claim["source"]["reference"] == "PMID:19732857" for claim in claims)
    assert any("->" in claim["statement"] and claim["about"]["reactants"] for claim in reactions)

    again = biomodels_import.import_model(PETERSON, "BIOMD0000000613", tmp_path, HUMAN, ["reactions"])
    assert again["components"] == again["claims"] == again["assumptions"] == []
    assert len(again["skipped"]) == 59


def test_imported_biomodels_component_runs_in_the_composite(tmp_path):
    biomodels_import.import_model(PETERSON, "BIOMD0000000613", tmp_path, HUMAN, [])
    component = records.read(tmp_path, "components", "biomodels-biomd0000000613")
    outputs = {port["name"] for port in component["outputs"]}
    scale = [{"component": component["id"], "parameter": "GFR", "factor": 0.3}]
    result = composite.run(tmp_path, [component], perturbation=scale, duration=240, interval=24)
    assert set(result["healthy"]) == outputs
    assert result["perturbed"]["PTH"] > 1.05 * result["healthy"]["PTH"]  # low GFR raises PTH


@pytest.mark.live
def test_biomodels_search_reaches_the_api():
    found = biomodels_import.search("Peterson2010 calcium homeostasis bone remodelling")
    assert "BIOMD0000000613" in {model["id"] for model in found["models"]}


# --- worker: applying decisions (no LLM involved) ---------------------------

MODEL = [INTESTINE, HEPATIC]
UNTESTED = "claim-dismech-f375a79848"  # Wilson urinary copper, readout evidence; no stored test


def claim_decision(**overrides):
    return {
        "decision": "test", "reason": "bears on urinary copper", "mapping": "Wilson patients as 5% ATP7B for ten years.",
        "perturbation": [{"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.05}],
        "duration_days": 3650,
        "comparison": {"kind": "direction", "observable": "J_urinary", "expected": "increased", "low": None,
                       "high": None, "arm": None, "reading": "increased urinary copper excretion"},
        "could_have_disagreed": "Yes, with a small release rate.",
        "assumptions": ["assume-bridge-wilson-as-residual-atp7b"], "new_assumptions": [], **overrides,
    }


def test_worker_claim_decision_becomes_a_recorded_test(root):
    claim = records.read(root, "claims", UNTESTED)
    (action,) = worker.apply_claim_decision(root, claim, claim_decision(), MODEL)
    test = records.read_ref(root, "tests", action["ref"])
    assert action["outcome"] == test["outcome"] == "agrees"
    assert test["context"]["conditions"]["interval_days"] == 30 and test["method"]["tolerance"] == 0.1
    assert test["compares"]["claim"] == f"{UNTESTED}@v1"


def test_worker_asks_about_several_claims_at_once_and_each_once(root):
    """Claims are asked about together and written one at a time; a declined one is recorded and not asked again."""
    import threading
    waiting = [item for item in queue(root) if item["kind"] == "claim"][:3]
    assert len(waiting) == 3
    declined, asked, together = waiting[1]["target"].rpartition("@v")[0], [], threading.Barrier(3, timeout=20)

    def scripted(system, prompt, schema, **options):
        if schema is not worker.CLAIM_SCHEMA:
            return {"lines": []}, {"model": "none", "cost_usd": 0.0}
        asked.append(prompt)
        together.wait()  # passes only if all three questions are out at the same time
        if declined in prompt.split("passage_the_claim_was_drawn_from")[0]:
            raise llm.Declined("no")
        decision = claim_decision(decision="uninformative", reason="Nothing it bears on.", perturbation=[],
                                  duration_days=None, comparison=None)
        return decision, {"model": "none", "cost_usd": 0.01}

    done = list(worker.work(root, MODEL, 3, ask=scripted, kinds=["claim"], only={item["target"] for item in waiting}, parallel=3))
    assert len(asked) == 3 and len(done) == 3
    errors = [record.get("error", "") for record in done]
    assert sum(error.startswith("Declined") for error in errors) == 1 and errors.count("") == 2
    assert sum(len(record["actions"]) for record in done) == 2


def test_a_declined_item_is_asked_again_only_when_asked_for_and_of_the_model_named(root):
    """A declined claim stays undone and is not offered again, unless the run says to take declined items up."""
    target = next(item for item in queue(root) if item["kind"] == "claim")["target"]
    asked = []

    def declining(system, prompt, schema, **options):
        if schema is worker.CLAIM_SCHEMA:
            raise llm.Declined("no")
        return {"lines": []}, {"model": "none", "cost_usd": 0.0}

    def answering(system, prompt, schema, **options):
        asked.append(options.get("model"))
        if schema is not worker.CLAIM_SCHEMA:
            return {"lines": []}, {"model": "none", "cost_usd": 0.0}
        decision = claim_decision(decision="uninformative", reason="Nothing it bears on.", perturbation=[],
                                  duration_days=None, comparison=None)
        return decision, {"model": options["model"], "cost_usd": 0.01}

    (first,) = worker.work(root, MODEL, 1, ask=declining, kinds=["claim"], only={target})
    assert first["error"].startswith("Declined")
    assert not list(worker.work(root, MODEL, 1, ask=answering, kinds=["claim"], only={target}))
    named = lambda system, prompt, schema, **options: answering(system, prompt, schema, **{"model": "other", **options})
    (second,) = worker.work(root, MODEL, 1, ask=named, kinds=["claim"], only={target}, again_declined=True)
    assert "error" not in second and second["llm"]["models"] == ["other"] and "other" in asked
    assert not list(worker.work(root, MODEL, 1, ask=named, kinds=["claim"], only={target}, again_declined=True))


def test_worker_can_record_a_claim_as_uninformative(root):
    claim = records.read(root, "claims", UNTESTED)
    decision = claim_decision(decision="uninformative", reason="No such observable.", perturbation=[],
                              duration_days=None, comparison=None)
    (action,) = worker.apply_claim_decision(root, claim, decision, MODEL)
    test = records.read_ref(root, "tests", action["ref"])
    assert test["outcome"] == "uninformative" and test["uninformative_because"] == "No such observable."


def test_worker_writes_the_new_assumption_a_test_needs(root):
    claim = records.read(root, "claims", UNTESTED)
    new = {"slug": "Wilson as zero ATP7B", "claim": "Wilson disease is complete ATP7B loss.", "alternative": "Residual activity.",
           "standing": "A guess.", "condition": "ATP7B activity 0"}
    actions = worker.apply_claim_decision(root, claim, claim_decision(new_assumptions=[new]), MODEL)
    assert actions[0] == {"wrote": "assumption", "ref": "assume-bridge-worker-wilson-as-zero-atp7b@v1"}
    written = records.read(root, "assumptions", "assume-bridge-worker-wilson-as-zero-atp7b")
    assert written["kind"] == "bridging" and written["standing"].startswith("Written by the worker")
    assert written["id"] in records.read_ref(root, "tests", actions[1]["ref"])["assumptions"]


def test_worker_decision_naming_a_missing_observable_fails(root):
    claim = records.read(root, "claims", UNTESTED)
    bad = claim_decision()
    bad["comparison"]["observable"] = "Cu_brain"
    with pytest.raises(KeyError, match="Cu_brain"):
        worker.apply_claim_decision(root, claim, bad, MODEL)
    with pytest.raises(ValueError, match="needs a comparison"):
        worker.apply_claim_decision(root, claim, claim_decision(comparison=None), MODEL)
    assert records.latest(root, "tests") == []


def test_an_alternative_is_compared_on_the_models_tests_without_storing_runs(tested):
    saturable, before = records.read(tested, "components", SATURABLE), len(records.latest(tested, "tests"))
    comparison = compare.compare(tested, saturable)
    assert comparison["summary"] == {"compared": 3, "same": 2, "differs": 1, "alternative_agrees": 3, "model_agrees": 2,
                                     "better": 1, "worse": 0, "not_runnable": 0}
    assert [(d["model"]["outcome"], d["alternative"]["outcome"]) for d in comparison["differs"]] == [("disagrees_unresolved", "agrees")]
    assert len(records.latest(tested, "tests")) == before  # the runs are not stored as tests
    assert compare.is_fresh(tested, saturable, comparison) and compare.refresh(tested)[0]["id"] == f"comparison-{LIMITED}"
    assert {item["target"] for item in queue(tested) if item["category"] == 3} == set()
    run_test(tested, {**spec("wilson-ncc"), "claim": UNTESTED})  # a new test of the model puts both out of date
    assert {item["target"] for item in queue(tested) if item["category"] == 3} == {f"{SATURABLE}@v1", f"{LIMITED}@v1"}


CANDIDATES = [
    {"kind": "change", "reason": "Loading saturates.", "assumptions": [],
     "changes": [{"component": None, "parameter": None, "value": None, "replace": HEPATIC, "with": SATURABLE}]},
    {"kind": "change", "reason": "More release.", "assumptions": [],
     "changes": [{"component": HEPATIC, "parameter": "k_release", "value": 0.05, "replace": None, "with": None}]},
    {"kind": "explanation", "reason": "Residual activity is lower than 5%.", "changes": [],
     "assumptions": ["assume-bridge-wilson-as-residual-atp7b"]},
    {"kind": "change", "reason": "Not a parameter.", "assumptions": [],
     "changes": [{"component": HEPATIC, "parameter": "k_nothing", "value": 1.0, "replace": None, "with": None}]},
]


def conflict_test(tested):
    return next(test for test in records.latest(tested, "tests") if test["outcome"] == "disagrees_unresolved")


def test_worker_regresses_every_proposed_change(tested):
    evaluated = worker.regress_candidates(tested, conflict_test(tested), CANDIDATES)
    assert [entry["report"]["summary"]["newly_agreeing"] for entry in evaluated[:2]] == [1, 1]
    assert "report" not in evaluated[2] and "k_nothing" in evaluated[3]["invalid"]


def test_worker_accepting_a_change_resolves_the_conflict_and_keeps_the_others(tested):
    test = conflict_test(tested)
    evaluated = worker.regress_candidates(tested, test, CANDIDATES)
    actions = worker.apply_resolution(tested, test, evaluated, 0, "The structural change is the right one.")
    assert records.read(tested, "components", HEPATIC)["version"] == 2
    written = {a["ref"]: a for a in actions if a.get("wrote") == "resolution"}
    assert sorted((a["status"], a["decision"]) for a in written.values()) == [
        ("accepted", "changes_model"), ("candidate", "changes_model"), ("candidate", "model_unchanged")]
    accepted = next(records.read_ref(tested, "resolutions", ref) for ref, a in written.items() if a["status"] == "accepted")
    assert accepted["new_versions"] == [f"{HEPATIC}@v2"] and "Decision: The structural change" in accepted["reason"]
    assert [a for a in actions if a.get("rejected")] == [{"rejected": "candidate", "index": 3, "why": evaluated[3]["invalid"]}]
    assert conflicts(tested) == []


def test_worker_can_leave_a_conflict_open_with_candidates(tested):
    test = conflict_test(tested)
    evaluated = worker.regress_candidates(tested, test, CANDIDATES)
    worker.apply_resolution(tested, test, evaluated, -1, "Nothing separates them.")
    (conflict,) = conflicts(tested)
    assert conflict["open"] and len(conflict["resolutions"]) == 3
    assert records.read(tested, "components", HEPATIC)["version"] == 1
    with pytest.raises(ValueError, match="not a usable candidate"):
        worker.apply_resolution(tested, test, evaluated, 3, "the invalid one")


ARTICLES = [{"pmid": "111", "title": "Copper in bile", "abstract": "Biliary copper excretion was 1.2 mg per day in healthy adults. It fell in cholestasis."},
            {"pmid": "222", "title": "Rats", "abstract": "In LEC rats hepatic copper rose with age."}]


def test_worker_keeps_only_verbatim_quotes_and_records_the_request(root):
    assumption = records.read(root, "assumptions", "assume-struct-biliary-excretion-linear")
    extraction = {"note": "", "claims": [
        {"pmid": "111", "quote": "Biliary copper excretion was 1.2 mg  per day in healthy adults.", "evidence_source": "HUMAN_CLINICAL",
         "organism": "human", "relevance": "Gives the healthy flux."},
        {"pmid": "222", "quote": "In LEC rats hepatic copper rose with age.", "evidence_source": "MODEL_ORGANISM",
         "organism": "LEC rat", "relevance": "Accumulation."},
        {"pmid": "111", "quote": "Biliary copper excretion doubled.", "evidence_source": "HUMAN_CLINICAL", "organism": "human", "relevance": "x"},
        {"pmid": "999", "quote": "Anything.", "evidence_source": "OTHER", "organism": "not stated", "relevance": "x"}]}
    searches = [{"source": "PubMed", "query": "biliary copper", "matches": 2, "read": ["111", "222"]}]
    actions = worker.apply_extraction(root, assumption, "Biliary copper flux against hepatic copper.", searches, ARTICLES, extraction)
    request = records.read_ref(root, "requests", actions[-1]["ref"])
    assert request["found"] and len(request["passages"]) == 2 and request["for"] == records.ref(assumption)
    assert [r["why"] for r in request["rejected"]] == ["not verbatim in the abstract", "no such abstract was fetched"]
    human, rat = (records.read_ref(root, "passages", ref) for ref in request["passages"])
    assert human["text"] == "Biliary copper excretion was 1.2 mg per day in healthy adults."
    assert human["source"]["reference"] == "PMID:111" and human["context"]["cell_types"] == assumption["context"]["cell_types"]
    assert human["attachments"][0]["requested_for"] == assumption["id"]
    assert rat["assumptions"] == ["assume-bridge-model-organism-struct-biliary-excretion-linear"]
    assert records.read(root, "assumptions", rat["assumptions"][0])["kind"] == "bridging"
    assert {item["target"] for item in queue(root) if item["kind"] == "passage"} == set(request["passages"])


def test_worker_records_a_search_that_found_nothing(root):
    assumption = records.read(root, "assumptions", "assume-struct-biliary-excretion-linear")
    actions = worker.apply_extraction(root, assumption, "need", [{"source": "PubMed", "query": "q", "matches": 0, "read": []}],
                                      [], {"claims": [], "note": "No abstracts were found."})
    request = records.read_ref(root, "requests", actions[-1]["ref"])
    assert request["found"] is False and request["passages"] == [] and request["searches"][0]["matches"] == 0


def test_worked_items_are_not_taken_again_until_something_changes(tested):
    def never(*args, **kwargs):
        raise AssertionError("an alternative item needs no LLM")

    item = next(item for item in queue(tested) if item["kind"] == "alternative" and SATURABLE in item["target"])
    record = worker.do_item(tested, item, MODEL, ask=never)
    assert record["llm"] == {"calls": 0, "cost_usd": 0, "models": []}
    assert [(a["wrote"], a["compared"], a["differs"]) for a in record["actions"]] == [("comparison", 3, 1)]
    assert record["fingerprint"] == worker.fingerprint(item)
    assert all(worker.fingerprint(i) != record["fingerprint"] for i in queue(tested))  # compared; it left the queue
    top = worker.next_item(tested)
    assert top["kind"] == "conflict"
    records.append(tested, "work", {"id": "work-x", "item": top, "fingerprint": worker.fingerprint(top), "actions": [],
                                    "notes": "", "llm": {"calls": 0, "cost_usd": 0, "models": []}, "run": record["run"]})
    assert worker.next_item(tested)["target"] != top["target"]


def test_a_conflict_left_open_is_not_worked_again_for_its_own_candidates(tested):
    test = conflict_test(tested)
    item = worker.next_item(tested, ["conflict"])
    records.append(tested, "work", {"id": "work-y", "item": item, "fingerprint": worker.fingerprint(item), "actions": [],
                                    "notes": "", "llm": {"calls": 0, "cost_usd": 0, "models": []},
                                    "run": {"timestamp": "t"}})
    worker.apply_resolution(tested, test, worker.regress_candidates(tested, test, CANDIDATES), -1, "open")
    assert conflicts(tested)[0]["open"] and worker.next_item(tested, ["conflict"]) is None
    run_test(tested, test["run"]["inputs"]["spec"])  # re-run to the same number: still not new work
    assert worker.next_item(tested, ["conflict"]) is None


def test_a_decision_the_library_rejects_is_recorded_not_raised(tested):
    def bad_claim_decision(system, prompt, schema, **options):
        decision = claim_decision()
        decision["comparison"]["observable"] = "Cu_brain"
        return decision, {"model": "none", "cost_usd": 0.0}

    item = next(item for item in queue(tested) if item["kind"] == "claim")
    record = worker.do_item(tested, item, MODEL, ask=bad_claim_decision)
    assert "Cu_brain" in record["error"] and record["actions"] == []
    assert worker.fingerprint(item) in {w["fingerprint"] for w in records.latest(tested, "work")}


# --- live: external services -----------------------------------------------

@pytest.mark.live
def test_pubmed_search_and_fetch():
    found = pubmed.search("Wilson disease hepatic copper content", 3)
    assert found["count"] > 10 and len(found["pmids"]) == 3
    assert any(article["abstract"] for article in pubmed.fetch(found["pmids"]))


@pytest.mark.live
def test_llm_answers_in_the_schema():
    answer, usage = llm.ask("Answer tersely.", "Is copper a metal?", {
        "type": "object", "properties": {"answer": {"type": "boolean"}}, "required": ["answer"], "additionalProperties": False})
    assert answer == {"answer": True} and usage["model"]


@pytest.mark.live
def test_worker_reads_a_claim_with_the_llm(root):
    claim = records.read(root, "claims", UNTESTED)
    decision, _ = worker.decide_claim(root, claim, MODEL)
    actions = worker.apply_claim_decision(root, claim, decision, MODEL)
    assert actions[-1]["wrote"] == "test"


# --- library browser -------------------------------------------------------

def test_trajectory_ends_where_a_plain_run_ends(root, components):
    series = composite.trajectory(root, components, perturbation=WILSON, duration=360, points=12)
    end = composite.run(root, components, perturbation=WILSON, duration=360, interval=30)
    assert len(series["time"]) == 13 and series["time"][-1] == 360
    assert {name: values[-1] for name, values in series["perturbed"].items()} == pytest.approx(end["perturbed"])
    assert series["healthy"]["Cu_hepatocyte"][0] == pytest.approx(10)


def test_site_holds_every_record_version_and_the_derived_views(tested):
    accept(tested, swap(SATURABLE))
    data = site.build_data(tested)
    assert [version["version"] for version in data["records"]["components"][HEPATIC]] == [1, 2]
    assert data["model"] == [f"{HEPATIC}@v2", f"{INTESTINE}@v1"]
    assert "Vmax_Cp_load" in data["model_source"][f"{HEPATIC}@v2"] and "k_Cp_load = 0.034" in data["model_source"][f"{HEPATIC}@v1"]
    assert data["parameter_values"][f"{HEPATIC}@v1"]["k_release"] == 0.005
    assert set(data["assumption_views"]) == set(data["records"]["assumptions"])
    assert len(data["queue"]) == len(queue(tested)) and not any(item["worked"] for item in data["queue"])
    scenario = data["scenarios"][0]
    assert scenario["label"] == "ATP7B_activity x 0.05, 3650 days" and len(scenario["tests"]) == 3
    assert len(scenario["series"]["time"]) == 61


def test_site_is_one_self_contained_page(tested, tmp_path_factory):
    out = site.build(tested, tmp_path_factory.mktemp("site") / "index.html")
    html = out.read_text()
    assert "/*DATA*/null" not in html and "<script src" not in html and 'rel="stylesheet"' not in html
    payload = html.split("const D = ", 1)[1].split(";\nconst R = D.records;", 1)[0]
    assert json.loads(payload)["records"]["claims"]


def test_site_has_a_page_for_predictions_and_shows_readings(tested, tmp_path_factory):
    html = site.build(tested, tmp_path_factory.mktemp("site") / "index.html").read_text()
    payload = json.loads(html.split("const D = ", 1)[1].split(";\nconst R = D.records;", 1)[0])
    assert "predictions" in payload["records"]
    assert '["predictions", "Predictions"]' in html  # in the navigation
    for page in ("  predictions: () =>", "  predictions: p =>"):  # the list and one prediction
        assert page in html
    assert html.count("${readingsTable(") == 3  # on a prediction, a citation and a difference


def test_structure_reads_pools_fluxes_and_what_gates_them(root, components):
    intestine, hepatic = (site.structure(root, component) for component in components)
    assert [s["id"] for s in hepatic["species"]] == ["Cu_hepatocyte", "Cu_plasma_Cp", "Cu_plasma_NCC"]
    bile = next(r for r in hepatic["reactions"] if r["id"] == "bile")
    assert bile["reactants"] == ["Cu_hepatocyte"] and bile["products"] == [] and "ATP7B_activity" in bile["parameters"]
    absorb = next(r for r in hepatic["reactions"] if r["id"] == "absorb")
    export = next(r for r in intestine["reactions"] if r["id"] == "export")
    # what lets the diagram join the two components: the input is the upstream reaction's rate
    assert absorb["rate"] in hepatic["inputs"] and intestine["rules"][absorb["rate"]] == export["rate"]


# --- passages and atomic claims --------------------------------------------

SENTENCE = ("The diagnosis of WD is commonly made on the basis of typical clinical and laboratory findings, including "
            "low serum ceruloplasmin, increased urinary copper excretion, and increased hepatic copper content.")
PARTS = [("Serum ceruloplasmin is low in Wilson disease.", "low serum ceruloplasmin"),
         ("Urinary copper excretion is increased in Wilson disease.", "increased urinary copper excretion"),
         ("Hepatic copper content is increased in Wilson disease.", "increased hepatic copper content")]


def split_decision(tests=None, extra=()):
    tests = tests or {}
    return {"note": "", "claims": [{"statement": statement, "span": span, "attachments": [], "tests": tests.get(span, [])}
                                   for statement, span in [*PARTS, *extra]]}


def test_a_passage_splits_into_claims_tied_to_its_words(tmp_path):
    import_evidence(SOURCES / "Wilsons_Disease.yaml", "a5307fe", tmp_path, HUMAN, ["biochemical"])
    passage = next(p for p in records.latest(tmp_path, "passages") if p["text"] == SENTENCE)
    assert passage in passages.unsplit(tmp_path)
    actions = passages.apply_split(tmp_path, passage, split_decision(extra=[("Copper is blue.", "copper is blue")]))
    claims = passages.claims_of(tmp_path, passage["id"])
    assert {(c["statement"], c["span"]) for c in claims} == set(PARTS)
    assert all(c["passage"] == f"{passage['id']}@v6" and c["span"] in SENTENCE and c["source"]["reference"] == "PMID:15205951" for c in claims)
    split = records.read(tmp_path, "passages", passage["id"])["split"]
    assert len(split["claims"]) == 3 and split["rejected"][0]["why"] == "span is not verbatim in the passage"
    assert actions[-1] == {"wrote": "passage", "ref": f"{passage['id']}@v7", "claims": 3, "rejected": 1}
    assert passage["id"] not in {p["id"] for p in passages.unsplit(tmp_path)}
    assert {item["kind"] for item in queue(tmp_path) if item["category"] >= 4} == {"passage", "claim"}


def test_a_test_of_an_atomic_claim_records_the_passage_and_the_words(root):
    passage, _ = passages.add_passage(root, SENTENCE, {"reference": "PMID:15205951", "title": "Wilson disease."},
                                      {"resource": "test"}, {"disease": {"id": "MONDO:0010200", "label": "Wilson disease"}}, [])
    passages.apply_split(root, passage, split_decision())
    hepatic = next(c for c in passages.claims_of(root, passage["id"]) if "Hepatic" in c["statement"])
    test = run_test(root, {**spec("wilson-hepatic-copper"), "claim": hepatic["id"]})
    assert test["observed"]["statement"] == "Hepatic copper content is increased in Wilson disease."
    assert test["observed"]["passage"] == SENTENCE and test["observed"]["span"] == "increased hepatic copper content"
    tested = {t["compares"]["claim"].rpartition("@v")[0] for t in records.latest(root, "tests")}
    assert [c["id"] in tested for c in passages.claims_of(root, passage["id"])].count(True) == 1  # one part of three


def test_migration_turns_whole_quote_claims_into_passages_and_carries_tests(tested):
    old = {t["prediction"]["observable"] if t["prediction"] else "none": t for t in records.latest(tested, "tests")}
    grouped = migrate.passages_from_claims(tested)
    passage_id = next(pid for pid in grouped if records.read(tested, "passages", pid)["text"] == SENTENCE)
    assert len(grouped[passage_id]) == 6 and len(records.read(tested, "passages", passage_id)["attachments"]) == 6
    assert {t["id"] for t in map(dict, migrate.earlier_tests(tested, grouped[passage_id]))} == \
        {old["Cu_plasma_Cp"]["id"], old["Cu_hepatocyte"]["id"], old["J_urinary"]["id"]}

    decision = split_decision({"low serum ceruloplasmin": [old["Cu_plasma_Cp"]["id"]],
                               "increased urinary copper excretion": [old["J_urinary"]["id"]],
                               "increased hepatic copper content": [old["Cu_hepatocyte"]["id"]]})
    result = migrate.carry_over(tested, passage_id, grouped[passage_id], decision)
    assert len(result["claims"]) == 3 and len(result["carried"]) == 3 and result["tests_not_carried"] == []
    assert sorted(e["outcome_after"] for e in result["carried"]) == ["agrees", "agrees", "disagrees_unresolved"]

    current = records.latest(tested, "claims")
    assert not any(c["id"] in grouped[passage_id] for c in current)
    assert all("superseded_by" in records.read(tested, "claims", claim_id) for claim_id in grouped[passage_id])
    live = {t["id"] for t in records.latest(tested, "tests")}
    assert not live & {old["Cu_plasma_Cp"]["id"], old["Cu_hepatocyte"]["id"], old["J_urinary"]["id"]}
    assert {e["to"].rpartition("@v")[0] for e in result["carried"]} <= live
    assert len(records.latest(tested, "tests", include_superseded=True)) == len(live) + 3
    (conflict,) = conflicts(tested)
    assert conflict["claim"].rpartition("@v")[0] == next(c["id"] for c in current if "ceruloplasmin" in c["statement"])


def test_migration_carries_resolutions_to_the_replacing_test(tested):
    old = conflict_test(tested)
    resolve(tested, resolution(old, status="accepted"))
    grouped = migrate.passages_from_claims(tested)
    passage_id = next(pid for pid in grouped if records.read(tested, "passages", pid)["text"] == SENTENCE)
    result = migrate.carry_over(tested, passage_id, grouped[passage_id], split_decision({"low serum ceruloplasmin": [old["id"]]}))
    (carried,) = result["carried"]
    assert carried["to"] in records.read(tested, "resolutions", "resolution-x")["tests"]
    (conflict,) = conflicts(tested)
    assert conflict["test"] == carried["to"] and not conflict["open"]
    assert len(result["tests_not_carried"]) == 2


def test_worker_splits_a_passage_from_the_queue(root):
    passage, _ = passages.add_passage(root, SENTENCE, {"reference": "PMID:15205951", "title": "Wilson disease."},
                                      {"resource": "test"}, {}, [])

    def scripted_split(system, prompt, schema, **options):
        assert SENTENCE in prompt
        return split_decision(), {"model": "none", "cost_usd": 0.0}

    item = next(item for item in queue(root) if item["kind"] == "passage")
    record = worker.do_item(root, item, MODEL, ask=scripted_split)
    assert [a["wrote"] for a in record["actions"]] == ["claim", "claim", "claim", "passage"]
    assert not [item for item in queue(root) if item["kind"] == "passage"]


@pytest.mark.live
def test_worker_splits_a_passage_with_the_llm(root):
    passage, _ = passages.add_passage(root, SENTENCE, {"reference": "PMID:15205951", "title": "Wilson disease."},
                                      {"resource": "test"}, {"disease": {"id": "MONDO:0010200", "label": "Wilson disease"}}, [])
    decision, _ = worker.decide_split(root, passage)
    passages.apply_split(root, passage, decision)
    assert len(passages.claims_of(root, passage["id"])) == 3


# --- one deterministic test counts once ------------------------------------

def reworded(name):
    """The same test as the named spec, written the way the worker writes it."""
    other = spec(name)
    other["conditions"]["duration_days"] = float(other["conditions"]["duration_days"])
    other["conditions"]["interval_days"] = float(other["conditions"]["interval_days"])
    other["mapping"], other["comparison"]["reading"] = "Said differently.", "Read the same way, in other words."
    other["assumptions"] = [*other["assumptions"], "assume-struct-biliary-excretion-linear"]
    return other


def test_identity_ignores_prose_and_number_format_but_not_what_is_run():
    base = spec("wilson-hepatic-copper")
    assert identity("c", base) == identity("c", reworded("wilson-hepatic-copper"))
    longer = spec("wilson-hepatic-copper")
    longer["conditions"]["duration_days"] = 7300
    looser = spec("wilson-hepatic-copper")
    looser["comparison"]["tolerance"] = 0.5
    assert len({identity("c", base), identity("c", longer), identity("c", looser), identity("d", base)}) == 4


def test_the_same_test_written_twice_is_one_test(root):
    first = run_test(root, spec("wilson-hepatic-copper"))
    second = run_test(root, reworded("wilson-hepatic-copper"))
    assert second["id"] == first["id"] and second["version"] == 2
    assert len(records.latest(root, "tests")) == 1
    assert "assume-struct-biliary-excretion-linear" in second["assumptions"]


def test_folding_keeps_one_of_each_identical_test(root):
    kept = run_test(root, spec("wilson-ceruloplasmin"))
    twin = {**kept, "id": "test-zz-twin", "version": 1, "assumptions": [*kept["assumptions"], "assume-struct-biliary-excretion-linear"]}
    twin["run"] = {**kept["run"], "inputs": {**kept["run"]["inputs"], "spec": reworded("wilson-ceruloplasmin")}}
    records.write(root, "tests", twin)
    other = run_test(root, spec("wilson-hepatic-copper"))
    resolve(root, resolution(records.read(root, "tests", "test-zz-twin")))
    assert len(records.latest(root, "tests")) == 3

    (fold,) = fold_duplicates(root)
    assert fold == {"kept": f"{kept['id']}@v2", "folded": ["test-zz-twin@v1"]}
    live = records.latest(root, "tests")
    assert sorted(t["id"] for t in live) == sorted([kept["id"], other["id"]])
    assert records.read(root, "tests", "test-zz-twin")["duplicate_of"] == f"{kept['id']}@v2"
    assert "assume-struct-biliary-excretion-linear" in records.read(root, "tests", kept["id"])["assumptions"]
    assert f"{kept['id']}@v2" in records.read(root, "resolutions", "resolution-x")["tests"]
    assert len(records.assumption_view(root, "assume-struct-cp-loading-linear")["coverage"]) == 1
    assert fold_duplicates(root) == []


# --- a cause is not a settlement -------------------------------------------

def test_identifying_the_cause_keeps_the_conflict_open(root):
    test = run_test(root, spec("wilson-ceruloplasmin"))
    blamed = resolve(root, resolution(test, decision="cause_identified", status="accepted",
                                      assumptions=["assume-struct-cp-loading-linear"]))
    (conflict,) = conflicts(root)
    assert conflict["open"] and conflict["cause"] == ["assume-struct-cp-loading-linear"]
    view = records.assumption_view(root, "assume-struct-cp-loading-linear")
    assert view["blamed"] == [records.ref(blamed)] and view["explains"] == []
    assert "Cause identified: assume-struct-cp-loading-linear" in queue(root)[0]["why"]
    with pytest.raises(ValueError, match="cause_identified needs the assumption"):
        resolve(root, resolution(test, id="resolution-z", decision="cause_identified", assumptions=[]))

    resolve(root, resolution(test, id="resolution-y", status="accepted"))  # a real explanation does close it
    assert not conflicts(root)[0]["open"]


def test_worker_records_a_cause_without_closing(tested):
    test = conflict_test(tested)
    candidates = [{"kind": "cause", "reason": "Linear loading is what is wrong.", "changes": [],
                   "assumptions": ["assume-struct-cp-loading-linear"]}]
    actions = worker.apply_resolution(tested, test, worker.regress_candidates(tested, test, candidates), 0, "It is the cause.")
    assert actions == [{"wrote": "resolution", "ref": actions[0]["ref"], "status": "accepted", "decision": "cause_identified"}]
    assert conflicts(tested)[0]["open"]


# --- a test checks one claim ------------------------------------------------

INTAKE = ("fractional copper absorption was significantly lower, but the amount absorbed was significantly higher")


def bundled_test(root):
    passage, _ = passages.add_passage(root, INTAKE, {"reference": "PMID:15817858", "title": "High copper intake."},
                                      {"resource": "test"}, {}, [])
    passages.apply_split(root, passage, {"note": "", "claims": [
        {"statement": "Fractional copper absorption was lower on high intake.", "span": "fractional copper absorption was significantly lower", "attachments": [], "tests": []},
        {"statement": "The amount of copper absorbed was higher on high intake.", "span": "the amount absorbed was significantly higher", "attachments": [], "tests": []}]})
    fraction, amount = sorted(passages.claims_of(root, passage["id"]), key=lambda c: c["statement"])
    test = run_test(root, {
        "claim": amount["id"], "model": MODEL, "mapping": "High intake as diet_Cu x 4.875.",
        "conditions": {"perturbation": [{"component": INTESTINE, "parameter": "diet_Cu", "factor": 4.875}],
                       "duration_days": 30, "interval_days": 30},
        "comparison": {"kind": "ratio_range", "observable": "J_absorbed", "low": 1, "high": 4.8, "reading": "both clauses"}})
    return test, fraction, amount


def review(fraction, amount):
    return {"verdict": "bundled", "note": "The upper bound comes from the other clause.", "parts": [
        {"claim": amount["id"], "kind": "direction", "expected": "increased", "low": None, "high": None, "arm": None,
         "reading": "the amount absorbed was higher", "could_have_disagreed": "No."},
        {"claim": fraction["id"], "kind": "ratio_range", "expected": None, "low": 0, "high": 4.8, "arm": None,
         "reading": "fractional absorption was lower", "could_have_disagreed": "Yes."}]}


def test_a_test_that_checks_two_claims_becomes_one_test_per_claim(root):
    test, fraction, amount = bundled_test(root)
    assert test["outcome"] == "disagrees_unresolved"
    resolve(root, resolution(test, decision="cause_identified", status="accepted",
                             assumptions=["assume-struct-absorption-unregulated"]))
    (action,) = worker.apply_review(root, test, review(fraction, amount))
    by_claim = {entry["claim"].rpartition("@v")[0]: entry for entry in action["with"]}
    assert by_claim[amount["id"]]["outcome"] == "agrees" and by_claim[fraction["id"]]["outcome"] == "disagrees_unresolved"

    live = {t["compares"]["claim"].rpartition("@v")[0]: t for t in records.latest(root, "tests")}
    assert set(live) == {amount["id"], fraction["id"]} and test["id"] not in {t["id"] for t in live.values()}
    assert records.read(root, "tests", test["id"])["replaced_by"] == [entry["test"] for entry in action["with"]]
    assert live[fraction["id"]]["context"]["conditions"] == test["context"]["conditions"]
    (conflict,) = conflicts(root)  # the disagreement moved to the claim it belongs to, with its cause
    assert conflict["claim"].startswith(fraction["id"]) and conflict["cause"] == ["assume-struct-absorption-unregulated"]


def test_a_review_that_finds_one_claim_changes_nothing(root):
    test, fraction, amount = bundled_test(root)
    assert worker.apply_review(root, test, {"verdict": "single", "parts": [], "note": ""}) == []
    assert records.read(root, "tests", test["id"]) == test
    with pytest.raises(ValueError, match="naming claims of the passage"):
        worker.apply_review(root, test, {"verdict": "bundled", "note": "", "parts": [{**review(fraction, amount)["parts"][0], "claim": "claim-nope"}]})
    assert [group[0]["id"] for group in worker.review_groups(root)] == [test["id"]]


def test_a_range_may_be_one_sided(root):
    below = run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=None, high=5))
    above = run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=5, high=None))
    assert (below["outcome"], above["outcome"]) == ("disagrees_unresolved", "agrees")
    assert above["observed"]["expected"] == {"low": 5, "high": None}
    with pytest.raises(ValueError, match="a low bound, a high bound or both"):
        run_test(root, ranged("wilson-hepatic-copper", kind="ratio_range", low=None, high=None))


def test_a_value_sitting_on_a_bound_has_not_cleared_it(root):
    # The intestinal model's absorbed fraction is fixed, so absorbed copper scales exactly with
    # intake. "Rose by less than intake did" must not pass on rounding.
    test, fraction, amount = bundled_test(root)
    exact = {**test["run"]["inputs"]["spec"], "claim": fraction["id"],
             "comparison": {"kind": "ratio_range", "observable": "J_absorbed", "low": None, "high": 4.875, "reading": "r"}}
    on_bound = run_test(root, exact)
    assert on_bound["prediction"]["ratio"] == pytest.approx(4.875, rel=1e-9)
    assert on_bound["prediction"]["on_bound"] is True and on_bound["outcome"] == "disagrees_unresolved"
    clear = run_test(root, {**exact, "comparison": {**exact["comparison"], "high": 5.0}})
    assert clear["outcome"] == "agrees" and "on_bound" not in clear["prediction"]


# --- the worker writes a new structure ---------------------------------------

def saturable_uptake(vmax=2.16):
    """An alternative intestinal component: uptake saturates in dietary copper."""
    text = composite.model_path(REPO / "library", records.read(REPO / "library", "components", INTESTINE, 1)).read_text()
    text = text.replace("f_uptake = 0.6;", f"Vmax_uptake = {vmax};\n  Km_uptake = 2.4;")
    text = text.replace("uptake: -> Cu_enterocyte; f_uptake * diet_Cu;", "uptake: -> Cu_enterocyte; Vmax_uptake * diet_Cu / (Km_uptake + diet_Cu);")
    text = text.replace("J_fecal_gut := (1 - f_uptake) * diet_Cu + k_shed * Cu_enterocyte;",
                        "J_fecal_gut := diet_Cu - Vmax_uptake * diet_Cu / (Km_uptake + diet_Cu) + k_shed * Cu_enterocyte;")
    assert "f_uptake" not in text
    return {"component": INTESTINE, "new_inputs": [],
            "name": "Saturable uptake", "reason": "Uptake saturates, so the fraction falls as intake rises.", "model": text,
            "assumption": {"claim": "Enterocyte copper uptake saturates in dietary copper.", "alternative": "Uptake is a fixed fraction.",
                           "standing": "Unexamined."},
            "new_parameters": [{"name": "Vmax_uptake", "units": "mg/day", "basis": "Calibrated to 0.72 mg/day at 1.2 mg/day intake."},
                               {"name": "Km_uptake", "units": "mg/day", "basis": "A guess."}]}


UNREGULATED = "assume-struct-absorption-unregulated"


def blamed_conflict(root):
    test, fraction, amount = bundled_test(root)
    (action,) = worker.apply_review(root, test, review(fraction, amount))
    disagreeing = next(records.read_ref(root, "tests", e["test"]) for e in action["with"] if e["outcome"] != "agrees")
    resolve(root, resolution(disagreeing, decision="cause_identified", status="accepted", assumptions=[UNREGULATED]))
    return disagreeing


def test_a_blamed_assumption_with_no_alternative_asks_for_a_structure(root):
    disagreeing = blamed_conflict(root)
    (item,) = [item for item in queue(root) if item["kind"] == "structure"]
    assert item["target"] == f"{UNREGULATED}@v1" and item["category"] == 1
    assert [t["id"] for t in worker.blamed_tests(root, UNREGULATED)] == [disagreeing["id"]]


def test_a_proposed_structure_is_checked_and_written(root):
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    written, actions = worker.build_alternative(root, MODEL, base, assumption, saturable_uptake())
    assert written["id"] == f"{INTESTINE}-saturable-uptake" and written["alternative_to"] == INTESTINE
    assert written["differs_by"] == [UNREGULATED] and written["written_by"] == "worker"
    names = {p["name"] for p in written["parameters"]}
    assert {"Vmax_uptake", "Km_uptake", "k_shed"} <= names and "f_uptake" not in names
    new = records.read(root, "assumptions", "assume-struct-worker-saturable-uptake-intestinal-absorption")
    assert new["applies_to"] == [written["id"]] and new["alternative_component"] == INTESTINE
    assert f"assume-param-{written['id']}-vmax-uptake@v1" in [a["ref"] for a in actions]
    healthy = composite.run(root, [written, records.read(root, "components", HEPATIC)], duration=365, interval=30)["healthy"]
    assert healthy["J_absorbed"] == pytest.approx(0.6, rel=0.01)
    assert f"{written['id']}@v1" in {item["target"] for item in queue(root) if item["kind"] == "alternative"}


def test_an_alternative_restates_the_basis_of_a_parameter_it_keeps(root):
    """A kept parameter given a new value says what the new value rests on; the base's basis is not carried over."""
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    proposal = saturable_uptake()
    proposal["new_parameters"].append({"name": "k_shed", "units": "1/day", "basis": "Restated for this alternative."})
    written, _ = worker.build_alternative(root, MODEL, base, assumption, proposal)
    (shed,) = [p for p in written["parameters"] if p["name"] == "k_shed"]
    assert shed["basis"] == "Written by the worker. Restated for this alternative."


def test_a_parameter_set_and_then_multiplied_in_one_arm_has_an_identity():
    """Holding a parameter at a value and scaling it later are two settings of one parameter; sorting them used to fail."""
    from mech_vivarium.runner import identity
    held = {"component": HEPATIC, "parameter": "ATP7B_activity", "value": 0.5}
    scaled = {"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 2.0, "after_history": True}
    both = spec("wilson-hepatic-copper")
    both["conditions"]["perturbation"], both["conditions"]["reference"] = [held, scaled], [scaled, held]
    swapped = yaml.safe_load(yaml.safe_dump(both))
    swapped["conditions"]["perturbation"] = [scaled, held]
    assert identity("claim-x", both) == identity("claim-x", swapped)
    plain = spec("wilson-hepatic-copper")
    assert identity("claim-x", plain) != identity("claim-x", both)


def test_a_setting_the_new_structure_replaced_still_runs(root):
    """A stored test sets a parameter the adopted structure no longer has; the component says what stands in its place."""
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    halved = spec("menkes-copper-export")
    halved["conditions"]["perturbation"] = [{"component": INTESTINE, "parameter": "f_uptake", "factor": 0.5}]
    before = run_test(root, halved)

    proposal = saturable_uptake()
    with pytest.raises(ValueError, match="replaced_settings must name"):
        worker.build_alternative(root, MODEL, base, assumption, {**proposal, "replaced_settings": [
            {"parameter": "k_shed", "by": "Vmax_uptake", "factor": 3.6, "why": "k_shed is still there"}]})
    proposal["name"] = "Saturable uptake, old setting carried"
    proposal["replaced_settings"] = [{"parameter": "f_uptake", "by": "Vmax_uptake", "factor": 3.6,
                                      "why": "Uptake at the usual intake is proportional to both."}]
    written, _ = worker.build_alternative(root, MODEL, base, assumption, proposal)
    settings = composite.current_settings([written], [{"component": written["id"], "parameter": "f_uptake", "value": 0.3},
                                                       {"component": written["id"], "parameter": "k_shed", "factor": 2.0}])
    assert settings == [{"component": written["id"], "parameter": "Vmax_uptake", "value": pytest.approx(1.08)},
                        {"component": written["id"], "parameter": "k_shed", "factor": 2.0}]

    change = accept(root, {"id": "proposal-carry", "reason": "test", "changes": [{"replace": INTESTINE, "with": written["id"]}]})
    adopted = records.read(root, "components", INTESTINE)
    assert adopted["replaced_settings"] == proposal["replaced_settings"]
    (rerun,) = [entry for entry in change["reconciled"] if entry["before"] == records.ref(before)]
    after = records.read_ref(root, "tests", rerun["after"])
    assert after["prediction"]["ratio"] == pytest.approx(before["prediction"]["ratio"], rel=0.02)


def test_a_structure_that_moves_the_healthy_state_is_rejected(root):
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    with pytest.raises(ValueError, match="does not sit at the base steady state"):
        worker.build_alternative(root, MODEL, base, assumption, saturable_uptake(vmax=4.0))
    rejected = records.read(root, "components", f"{INTESTINE}-saturable-uptake")
    assert rejected["adopted_as"] == "rejected" and "Rejected at validation" in rejected["description"]
    assert not [item for item in queue(root) if item["kind"] == "alternative" and INTESTINE in item["target"]]

    broken = saturable_uptake()
    broken["name"], broken["model"] = "No output", broken["model"].replace("J_absorbed :=", "J_gone :=")
    with pytest.raises(ValueError, match="lacks inputs or outputs.*J_absorbed"):
        worker.build_alternative(root, MODEL, base, assumption, broken)
    garbage = {**saturable_uptake(), "name": "Garbage", "model": "this is not antimony ->"}
    with pytest.raises(ValueError, match="does not load"):
        worker.build_alternative(root, MODEL, base, assumption, garbage)


def test_worker_writes_tests_and_adopts_a_structure(root):
    disagreeing = blamed_conflict(root)

    def scripted(system, prompt, schema, **options):
        answer = saturable_uptake() if schema is worker.STRUCTURE_SCHEMA else {"choice": 0, "reason": "The regression is clean."}
        return answer, {"model": "none", "cost_usd": 0.0}

    item = next(item for item in queue(root) if item["kind"] == "structure")
    record = worker.do_item(root, item, MODEL, ask=scripted)
    assert "error" not in record and record["llm"]["calls"] == 2
    wrote = [a.get("wrote") for a in record["actions"]]
    assert wrote[0] == "component" and "change" in wrote and wrote[-1] == "resolution"

    intestine = records.read(root, "components", INTESTINE)
    assert intestine["version"] == 2 and "Vmax_uptake" in composite.model_path(root, intestine).read_text()
    assert records.read(root, "components", f"{INTESTINE}-saturable-uptake")["adopted_as"] == f"{INTESTINE}@v2"
    assert records.read(root, "assumptions", UNREGULATED)["applies_to"] == [HEPATIC]
    assert conflicts(root) == []  # the fractional-absorption test now agrees
    rerun = records.read(root, "tests", disagreeing["id"])
    assert rerun["outcome"] == "agrees" and rerun["prediction"]["ratio"] < 4.875
    assert not [i for i in queue(root) if i["kind"] in ("structure", "alternative") and INTESTINE in i["target"]]


# --- the worker widens the model -------------------------------------------

def brain_component(k_out=0.005):
    return {
        "decision": "extend", "reason": "Influx 0.1 x 0.3 = 0.03 mg/day balances efflux 0.005 x 6.",
        "name": "Brain copper", "description": "A brain copper pool fed from non-ceruloplasmin plasma copper.",
        "model": f"""model copper_brain()
  compartment brain = 1;
  species Cu_brain in brain; Cu_brain = 6;
  Cu_plasma_NCC = 0.3;      // input: non-ceruloplasmin plasma copper, mg
  k_brain_in = 0.1;         // uptake across the blood-brain barrier, /day
  k_brain_out = {k_out};      // efflux, /day
  brain_in: -> Cu_brain; k_brain_in * Cu_plasma_NCC;
  brain_out: Cu_brain -> ; k_brain_out * Cu_brain;
  J_brain_in := k_brain_in * Cu_plasma_NCC;
  J_brain_out := k_brain_out * Cu_brain;
end""",
        "inputs": ["Cu_plasma_NCC"],
        "outputs": [{"name": "Cu_brain", "units": "mg", "description": "Brain copper"},
                    {"name": "J_brain_in", "units": "mg/day", "description": "Copper entering the brain"},
                    {"name": "J_brain_out", "units": "mg/day", "description": "Copper leaving the brain"}],
        "fluxes": [
            {"reaction": "brain_in", "readable_as": "J_brain_in", "label": "into the brain", "meaning": "Copper entering the brain from plasma.",
             "from": "plasma", "to": "brain copper", "units": "mg/day", "measured_as": "Brain uptake of a copper tracer."},
            {"reaction": "brain_out", "readable_as": "J_brain_out", "label": "leaving the brain", "meaning": "Copper leaving the brain.",
             "from": "brain copper", "to": "lost", "units": "mg/day", "measured_as": "Not measured directly."}],
        "parameters": [{"name": "k_brain_in", "units": "1/day", "basis": "A guess."},
                       {"name": "k_brain_out", "units": "1/day", "basis": "A guess."}],
        "assumptions": [{"claim": "Brain copper uptake is proportional to non-ceruloplasmin plasma copper.",
                         "alternative": "Uptake is regulated at the barrier.", "standing": "Unexamined."}],
        "condition": "Adult, in vivo.",
    }


def copper_model(root):
    return records.append(root, "models", {"id": "copper", "name": "Copper handling", "components": MODEL, "created": "2026-12-22"})


def test_an_untestable_claim_is_a_gap_in_the_queue(root):
    test = run_test(root, spec("wilson-hepatic-iron"))
    gaps = [item for item in queue(root) if item["kind"] == "gap"]
    assert [item["target"] for item in gaps] == [records.ref(test)] and gaps[0]["category"] == 5


def test_a_proposed_component_is_checked_and_written(root):
    claim = records.read(root, "claims", UNTESTED)
    written, actions = worker.build_component(root, MODEL, claim, brain_component())
    assert written["id"] == "copper-brain-copper" and written["written_for"] == [f"{UNTESTED}@v1"]
    assert written["inputs"] == [{"name": "Cu_plasma_NCC", "units": "mg", "description": "Read from the model."}]
    assert [p["name"] for p in written["parameters"]] == ["k_brain_in", "k_brain_out"]
    assert [a["ref"] for a in actions][:2] == ["copper-brain-copper@v1", "assume-struct-worker-brain-copper-1@v1"]
    everything = [*(records.read(root, "components", cid) for cid in MODEL), written]
    wilson = composite.run(root, everything, perturbation=WILSON, duration=3650, interval=30)
    assert wilson["perturbed"]["Cu_brain"] > 2 * wilson["healthy"]["Cu_brain"]  # brain copper follows plasma NCC
    assert composite.depends_on(everything, "Cu_brain") == [f"copper-brain-copper@v1", f"{HEPATIC}@v1", f"{INTESTINE}@v1"]


def test_a_component_that_breaks_the_rules_is_rejected(root):
    claim = records.read(root, "claims", UNTESTED)
    drifting = brain_component(k_out=0.0)
    with pytest.raises(ValueError, match="does not settle"):
        worker.build_component(root, MODEL, claim, drifting)
    assert records.read(root, "components", "copper-brain-copper")["adopted_as"] == "rejected"
    reads_nothing_real = {**brain_component(), "name": "Brain two", "inputs": ["Cu_spleen"]}
    with pytest.raises(ValueError, match="Cu_spleen is not something the model writes"):
        worker.build_component(root, MODEL, claim, reads_nothing_real)
    collides = {**brain_component(), "name": "Brain three",
                "outputs": [{"name": "Cu_plasma_NCC", "units": "mg", "description": "x"}]}
    with pytest.raises(ValueError, match="already written by the model"):
        worker.build_component(root, MODEL, claim, collides)


def plan(*claim_ids):
    return {"note": "", "proposals": [{"name": "Brain copper", "adds": "Cu_brain, mg", "reads": ["Cu_plasma_NCC"],
                                       "claims": list(claim_ids), "why": "Reaches the brain claims."}]}


def test_worker_widens_the_model_and_tests_the_claim(root):
    copper_model(root)
    untestable = run_test(root, {**spec("wilson-hepatic-iron"), "claim": UNTESTED})
    other = run_test(root, spec("wilson-hepatic-iron"))  # a second untestable claim the addition does not reach

    def scripted(system, prompt, schema, **options):
        if schema is worker.PLAN_SCHEMA:
            assert UNTESTED in prompt and other["compares"]["claim"].rpartition("@v")[0] in prompt
            return plan(UNTESTED, "claim-not-in-the-library"), {"model": "none", "cost_usd": 0.0}
        if schema is worker.EXTEND_SCHEMA:
            return brain_component(), {"model": "none", "cost_usd": 0.0}
        decision = claim_decision()
        decision["comparison"]["observable"] = "Cu_brain"
        return decision, {"model": "none", "cost_usd": 0.0}

    item = next(item for item in queue(root) if item["kind"] == "widen")
    assert item["target"] == "copper@v1" and worker.belongs(root, item, "copper")
    record = worker.do_item(root, item, "copper", ask=scripted)
    assert "error" not in record and record["llm"]["calls"] == 3
    assert records.read(root, "models", "copper")["components"] == [*MODEL, "copper-brain-copper"]
    assert records.read(root, "components", "copper-brain-copper")["written_for"] == [f"{UNTESTED}@v1"]
    new = next(records.read_ref(root, "tests", a["ref"]) for a in record["actions"] if a.get("wrote") == "test")
    assert new["prediction"]["observable"] == "Cu_brain" and new["outcome"] == "agrees"
    assert new["context"]["informed_the_model"] == ["copper-brain-copper@v1"]  # not an independent test
    assert records.read(root, "tests", untestable["id"])["replaced_by"] == [records.ref(new)]
    # the model grew, so it is asked again what to add, and the claim it did not reach is worth another look
    assert next(i for i in queue(root) if i["kind"] == "widen")["target"] == "copper@v2"
    assert [i["target"] for i in queue(root) if i["kind"] == "gap"] == [records.ref(other)]


def test_worker_can_find_nothing_worth_adding(root):
    copper_model(root)
    untestable = run_test(root, spec("wilson-hepatic-iron"))

    def scripted(system, prompt, schema, **options):
        return {"proposals": [], "note": "What is left is about study design."}, {"model": "none", "cost_usd": 0.0}

    record = worker.do_item(root, next(i for i in queue(root) if i["kind"] == "widen"), "copper", ask=scripted)
    assert record["actions"] == [] and record["notes"].startswith("Nothing worth adding: What is left")
    assert records.read(root, "tests", untestable["id"]) == untestable and worker.next_item(root, ["widen", "gap"]) is None


def test_a_gap_is_retested_before_the_model_is_widened_again(root):
    copper_model(root)
    claim = records.read(root, "claims", UNTESTED)
    untestable = run_test(root, {**spec("wilson-hepatic-iron"), "claim": UNTESTED})
    brain, _ = worker.build_component(root, MODEL, records.read(root, "claims", "claim-dismech-069483c5a1"), brain_component())
    worker.add_to_model(root, "copper", brain, "added for another claim")
    asked = []

    def scripted(system, prompt, schema, **options):
        asked.append(schema)
        decision = claim_decision()
        decision["comparison"]["observable"] = "Cu_brain"
        return decision, {"model": "none", "cost_usd": 0.0}

    record = worker.do_item(root, next(i for i in queue(root) if i["kind"] == "gap"), "copper", ask=scripted)
    assert asked == [worker.CLAIM_SCHEMA] and record["notes"].startswith("Testable now that the model is wider")
    new = records.read_ref(root, "tests", record["actions"][-1]["ref"])
    assert new["prediction"]["observable"] == "Cu_brain" and "informed_the_model" not in new["context"]
    assert records.read(root, "tests", untestable["id"])["replaced_by"] == [records.ref(new)]


def test_retiring_an_alternative_does_not_make_its_runs_stale(tested):
    compare.compare(tested, records.read(tested, "components", LIMITED))
    assert stale_tests(tested) == []
    records.append(tested, "components", {**records.read(tested, "components", LIMITED), "adopted_as": "rejected"})
    assert stale_tests(tested) == []
    accept(tested, swap(SATURABLE))  # which marks SATURABLE adopted; a second change must still be acceptable
    assert stale_tests(tested) == []
    accept(tested, proposal(0.05))


def test_a_disagreeing_run_against_an_alternative_is_not_a_conflict(tested):
    for test in compare.model_tests(tested, HEPATIC):  # stored runs against an alternative, as older libraries hold
        run_test(tested, {**compare.swapped_spec(test["run"]["inputs"]["spec"], HEPATIC, LIMITED), "mapping": "against the alternative"})
    against_alternative = [t for t in records.latest(tested, "tests") if LIMITED in str(t["compares"]["model"])]
    assert any(t["outcome"] == "disagrees_unresolved" for t in against_alternative) or len(against_alternative) == 3
    assert [c["test"] for c in conflicts(tested)] == [records.ref(conflict_test(tested))]


# --- more than one model ----------------------------------------------------

def test_work_is_routed_to_the_model_it_was_gathered_for(root):
    copper_model(root)
    records.append(root, "models", {"id": "iron", "name": "Iron", "components": [HEPATIC], "created": "2026-12-23"})
    assert worker.default_model(root) == "copper"
    import_evidence(SOURCES / "Menkes_Disease.yaml", "a5307fe", root, HUMAN, ["biochemical/0"], model="iron")
    tagged = next(p for p in records.latest(root, "passages") if p["context"].get("model") == "iron")
    untagged, _ = passages.add_passage(root, SENTENCE, {"reference": "PMID:15205951", "title": "t"}, {"resource": "test"}, {}, [])
    items = {item["target"]: item for item in queue(root) if item["kind"] == "passage"}
    assert worker.belongs(root, items[records.ref(tagged)], "iron") and not worker.belongs(root, items[records.ref(tagged)], "copper")
    assert worker.belongs(root, items[records.ref(untagged)], "copper") and not worker.belongs(root, items[records.ref(untagged)], "iron")
    assert worker.next_item(root, ["passage"], "iron")["target"] == records.ref(tagged)
    passages.apply_split(root, tagged, {"note": "", "claims": [{"statement": "Serum copper is low in Menkes disease.",
                                                               "span": "low copper", "attachments": [], "tests": []}]})
    claim_item = next(item for item in queue(root) if item["kind"] == "claim" and "Menkes" in records.read_ref(root, "claims", item["target"])["statement"])
    assert worker.belongs(root, claim_item, "iron") and not worker.belongs(root, claim_item, "copper")
    intestinal = {"kind": "assumption", "target": "assume-param-copper-intestinal-absorption-k-shed@v1"}
    assert worker.belongs(root, intestinal, "copper") and not worker.belongs(root, intestinal, "iron")


def test_human_evidence_for_a_mouse_model_gets_a_cross_species_bridge(tmp_path):
    mouse = {"id": "NCBITaxon:10090", "label": "Mus musculus"}
    written = import_evidence(SOURCES / "Menkes_Disease.yaml", "a5307fe", tmp_path, mouse, ["biochemical/0"], model="iron")
    (passage,) = records.latest(tmp_path, "passages")
    assert len(passage["assumptions"]) == 2 and passage["context"]["model"] == "iron"
    cross = next(records.read(tmp_path, "assumptions", a) for a in passage["assumptions"] if "human-to-model" in a)
    assert "holds in Mus musculus" in cross["claim"] and len(written["assumptions"]) == 2


def test_an_alternative_may_read_what_another_component_writes(root):
    claim = records.read(root, "claims", UNTESTED)
    brain, _ = worker.build_component(root, MODEL, claim, brain_component())
    model = [*MODEL, brain["id"]]
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    reads_brain = saturable_uptake()
    reads_brain["model"] = reads_brain["model"].replace("  diet_Cu = 1.2;", "  Cu_brain = 6;    // input: brain copper, mg\n  diet_Cu = 1.2;")
    reads_brain["model"] = reads_brain["model"].replace("Vmax_uptake * diet_Cu / (Km_uptake + diet_Cu);", "Vmax_uptake * diet_Cu / (Km_uptake + diet_Cu) * 6 / Cu_brain;", 1)
    reads_brain["new_inputs"] = ["Cu_brain"]
    written, _ = worker.build_alternative(root, model, base, assumption, reads_brain)
    assert [port["name"] for port in written["inputs"]] == ["Cu_brain"]
    wider = [written, records.read(root, "components", HEPATIC), brain]
    assert f"{brain['id']}@v1" in composite.depends_on(wider, "J_absorbed")  # the loop is in the wiring now

    unknown = {**saturable_uptake(), "name": "Reads nothing real", "new_inputs": ["Cu_spleen"]}
    with pytest.raises(ValueError, match="new_inputs must be written by another component"):
        worker.build_alternative(root, model, base, assumption, unknown)


def test_a_test_of_the_smaller_model_pulls_in_what_an_alternative_reads(tested):
    claim = records.read(tested, "claims", UNTESTED)
    brain, _ = worker.build_component(tested, MODEL, claim, brain_component())
    base, assumption = records.read(tested, "components", INTESTINE), records.read(tested, "assumptions", UNREGULATED)
    reads_brain = saturable_uptake()
    reads_brain["model"] = reads_brain["model"].replace("  diet_Cu = 1.2;", "  Cu_brain = 6;    // input: brain copper, mg\n  diet_Cu = 1.2;")
    reads_brain["new_inputs"] = ["Cu_brain"]
    alternative, _ = worker.build_alternative(tested, [*MODEL, brain["id"]], base, assumption, reads_brain)

    comparison = compare.compare(tested, alternative)  # the stored specs name only the two components
    assert comparison["summary"]["compared"] == 4 and comparison["summary"]["not_runnable"] == 0
    report = regress(tested, {"id": "p-reads", "reason": "t", "changes": [{"replace": INTESTINE, "with": alternative["id"]}]})
    assert report["summary"]["newly_disagreeing"] == 0 and len(report["tests"]) == 4

    orphan = {**alternative, "inputs": [{"name": "Cu_spleen", "units": "mg", "description": "x"}]}
    with pytest.raises(KeyError, match="Cu_spleen.*no component"):
        composite.with_providers(tested, [orphan])


def test_an_imported_sbml_model_reads_as_antimony(tmp_path):
    biomodels_import.import_model(PETERSON, "BIOMD0000000613", tmp_path, HUMAN, [])
    component = records.read(tmp_path, "components", "biomodels-biomd0000000613")
    text = composite.model_text(tmp_path, component)
    assert text.lstrip().startswith("//") or "model " in text
    assert "PTH" in text and ("->" in text or "=>" in text)
    drawn = site.structure(tmp_path, component)
    assert len(drawn["reactions"]) == 58 and all("rate" in r for r in drawn["reactions"])
    assert "model_source" in worker._component_brief(tmp_path, component)


def test_a_declined_request_is_recorded_and_the_item_left_undone(tested):
    def declines(system, prompt, schema, **options):
        raise llm.Declined("safeguards flagged this session")

    item = next(item for item in queue(tested) if item["kind"] == "claim")
    record = worker.do_item(tested, item, MODEL, ask=declines)
    assert record["error"].startswith("Declined by the model's safeguards") and record["actions"] == []
    assert worker.next_item(tested, ["claim"])["target"] != item["target"]


# --- full text and tables ---------------------------------------------------

JATS = b"""<pmc-articleset><article><front/><body>
<sec><title>Results</title><p>Serum copper was lower in patients (p &lt; 0.001).</p>
<table-wrap id="t1"><label>Table 1</label><caption><p>Parameters of copper metabolism.</p></caption>
<table><thead><tr><th/><th>Healthy volunteers</th><th>Patients with WD</th></tr></thead>
<tbody><tr><td>N</td><td>75</td><td>76</td></tr>
<tr><td>Serum copper, ug/dL (mean)</td><td>110</td><td>45</td></tr>
<tr><td colspan="3">Presentation</td></tr></tbody></table></table-wrap></sec>
</body></article></pmc-articleset>"""
ROW = "Table 1 (Parameters of copper metabolism.) :: Serum copper, ug/dL (mean) :: Healthy volunteers = 110; Patients with WD = 45"


def test_a_table_is_rendered_one_self_contained_line_per_row():
    text = pubmed.render_fulltext(JATS)
    lines = text.split("\n")
    assert lines[0] == "Table 1 (Parameters of copper metabolism.) :: N :: Healthy volunteers = 75; Patients with WD = 76"
    assert lines[1] == ROW and len(lines) == 3  # the row with nothing but a label is dropped
    assert lines[2] == "[Results] Serum copper was lower in patients (p < 0.001)."
    assert pubmed.render_fulltext(b"<pmc-articleset><article><front/></article></pmc-articleset>") is None


def test_a_quote_from_full_text_is_checked_against_the_full_text(root):
    assumption = records.read(root, "assumptions", "assume-struct-cp-loading-linear")
    paper = {"pmid": "333", "title": "Copper in WD", "abstract": passages.squash(pubmed.render_fulltext(JATS)), "pmcid": "9"}
    found = [{"pmid": "333", "quote": ROW, "evidence_source": "HUMAN_CLINICAL", "organism": "human", "relevance": "Serum copper in both groups."},
             {"pmid": "333", "quote": "Serum copper was 45 in patients.", "evidence_source": "HUMAN_CLINICAL", "organism": "human", "relevance": "x"}]
    actions = worker.apply_extraction(root, assumption, "serum copper", [], [], {"claims": [], "note": ""}, [paper], found)
    request = records.read_ref(root, "requests", actions[-1]["ref"])
    (kept,) = request["passages"]
    passage = records.read_ref(root, "passages", kept)
    assert passage["text"] == ROW and passage["attachments"][0]["where"] == "table" and passage["attachments"][0]["pmcid"] == "PMC9"
    assert request["rejected"][0]["why"] == "not verbatim in the full text"
    passages.apply_split(root, passage, {"note": "", "claims": [{"statement": "Mean serum copper is 45 ug/dL in Wilson disease patients against 110 in healthy volunteers.",
                                                               "span": ROW, "attachments": [0], "tests": []}]})
    (claim,) = passages.claims_of(root, passage["id"])
    assert claim["depth"] == 1 and "line of a table" in claim["strength"]


@pytest.mark.live
def test_full_text_is_fetched_from_pmc():
    pmcid = pubmed.pmc_id("39139457")
    assert pmcid and "Table 1" in pubmed.fulltext(pmcid)
    assert pubmed.pmc_id("9625096") is None  # not in PubMed Central


def test_conditions_read_from_the_paper_are_stored_with_the_test(root):
    claim = records.read(root, "claims", UNTESTED)
    lines = ["Dietary copper intake was 0.66 mg/d for 24 d.", "Eleven young men took part."]
    actions = worker.apply_claim_decision(root, claim, claim_decision(), MODEL, lines)
    test = records.read_ref(root, "tests", actions[-1]["ref"])
    assert test["context"]["source_details"] == lines and test["run"]["inputs"]["spec"]["source_details"] == lines
    assert replay(root, test)["reproduces"]


def test_source_details_needs_an_open_access_pmid():
    assert worker.source_details({"source": {"reference": "ORPHA:905"}, "statement": "x"}) == ([], [])


def test_a_settled_misfit_no_longer_asks_for_a_structure(root):
    disagreeing = blamed_conflict(root)
    assert [i for i in queue(root) if i["kind"] == "structure"]
    base, assumption = records.read(root, "components", INTESTINE), records.read(root, "assumptions", UNREGULATED)
    alternative, _ = worker.build_alternative(root, MODEL, base, assumption, saturable_uptake())
    accept(root, {"id": "p-settle", "reason": "t", "changes": [{"replace": INTESTINE, "with": alternative["id"]}]})
    assert records.read(root, "tests", disagreeing["id"])["outcome"] == "agrees"
    assert worker.blamed_tests(root, UNREGULATED) == []
    assert not [i for i in queue(root) if i["kind"] == "structure"]
    actions, note, used = worker.try_alternative(root, assumption, records.read(root, "components", LIMITED), "r")
    assert note.startswith("No live misfit") and used["cost_usd"] == 0.0


def test_a_conflict_rerun_to_the_same_number_is_not_new_work(tested):
    test = conflict_test(tested)
    item = worker.next_item(tested, ["conflict"])
    records.append(tested, "work", {"id": "work-c", "item": item, "fingerprint": worker.fingerprint(item), "actions": [],
                                    "notes": "", "llm": {"calls": 0, "cost_usd": 0, "models": []}, "run": {"timestamp": "t"}})
    same = run_test(tested, test["run"]["inputs"]["spec"])  # what reconciling after an unrelated change does
    assert same["version"] == 2 and worker.next_item(tested, ["conflict"]) is None
    accept(tested, proposal(0.007))  # a change that moves the number: the conflict is worth another look
    moved = records.read(tested, "tests", test["id"])
    assert moved["outcome"] == "disagrees_unresolved" and moved["prediction"]["ratio"] != pytest.approx(test["prediction"]["ratio"])
    assert worker.next_item(tested, ["conflict"])["target"] == records.ref(moved)


def test_an_unreachable_source_leaves_the_item_to_be_taken_again(tested):
    import urllib.error

    def unreachable(system, prompt, schema, **options):
        raise urllib.error.URLError("network is down")

    item = next(item for item in queue(tested) if item["kind"] == "claim")
    record = worker.do_item(tested, item, MODEL, ask=unreachable)
    assert record["error"].startswith("Unavailable:") and record["actions"] == []
    assert worker.next_item(tested, ["claim"])["target"] == item["target"]  # still to do
    done = list(worker.work(tested, MODEL, items=3, ask=unreachable, kinds=["claim"]))
    assert len({d["item"]["target"] for d in done}) == len(done)  # but not twice in one run


def short_diet_test(root, interval):
    """Six days on a low-copper diet, read at the liver: the effect has to cross from gut to liver."""
    return run_test(root, {
        "claim": UNTESTED, "model": MODEL, "mapping": "Low-copper diet for six days.",
        "conditions": {"perturbation": [{"component": INTESTINE, "parameter": "diet_Cu", "factor": 0.3}],
                       "duration_days": 6, "interval_days": interval},
        "comparison": {"kind": "ratio_range", "observable": "Cu_hepatocyte", "low": None, "high": 0.999, "reading": "falls"}})


def test_an_effect_needs_several_intervals_to_cross_between_components(root):
    coarse = short_diet_test(root, 6)
    assert coarse["prediction"]["ratio"] == pytest.approx(1.0, abs=1e-9)  # one interval: the liver never sees the diet
    assert coarse["outcome"] == "disagrees_unresolved" and [t["id"] for t in coarsely_coupled(root)] == [coarse["id"]]
    resolve(root, resolution(coarse))
    (change,) = refine_coupling(root)
    fine = records.read_ref(root, "tests", change["to"])
    assert fine["context"]["conditions"]["interval_days"] == pytest.approx(0.15) and fine["prediction"]["ratio"] < 0.999
    assert (change["outcome_before"], change["outcome_after"]) == ("disagrees_unresolved", "agrees")
    assert records.read(root, "tests", coarse["id"])["replaced_by"] == [change["to"]]
    assert coarsely_coupled(root) == [] and refine_coupling(root) == []
    assert worker.coupling_interval(6) == pytest.approx(0.15) and worker.coupling_interval(3650) == 30.0


def test_regression_counts_runs_against_alternatives_apart(tested):
    for test in compare.model_tests(tested, HEPATIC):  # stored runs against an alternative, as older libraries hold
        run_test(tested, {**compare.swapped_spec(test["run"]["inputs"]["spec"], HEPATIC, LIMITED), "mapping": "against the alternative"})
    upstream = {"id": "p-up", "reason": "t", "changes": [{"component": INTESTINE, "parameter": "f_uptake", "value": 0.5}]}
    report = regress(tested, upstream)  # the gut feeds both the hepatic component and its alternative
    against = [entry for entry in report["tests"] if entry["against_alternative"]]
    assert len(against) == 3 and len(report["tests"]) == 7
    assert sum(report["summary"]["of_the_model"].values()) == 4
    assert sum(report["summary"][k] for k in ("unchanged", "newly_disagreeing", "newly_agreeing")) == 7


def test_a_malformed_review_leaves_the_test_alone(root):
    test, fraction, amount = bundled_test(root)

    def malformed(system, prompt, schema, **options):
        answer = review(fraction, amount)
        answer["parts"][0]["claim"] = f"{amount['id']}: the amount absorbed"
        return answer, {"model": "none", "cost_usd": 0.0}

    ((reviewed, decision, actions),) = list(worker.review_tests(root, ask=malformed))
    assert decision["verdict"] == "not applied" and actions == [] and records.read(root, "tests", test["id"]) == test


def test_table_rows_are_split_and_tested_before_softer_material(root):
    source = {"reference": "PMID:333", "title": "t"}
    soft, _ = passages.add_passage(root, "Copper matters.", source, {"resource": "PubMed abstract"}, {}, [])
    text, _ = passages.add_passage(root, "Serum copper was lower.", source, {"resource": "PMC full text", "where": "text"}, {}, [])
    row, _ = passages.add_passage(root, ROW, source, {"resource": "PMC full text", "where": "table"}, {}, [])
    order = [item["target"] for item in queue(root) if item["kind"] == "passage"]
    assert order == [records.ref(row), records.ref(text), records.ref(soft)]
    passages.apply_split(root, row, {"note": "", "claims": [{"statement": "Mean serum copper is 45 in WD.", "span": ROW, "attachments": [0], "tests": []}]})
    passages.apply_split(root, soft, {"note": "", "claims": [{"statement": "Copper matters to people.", "span": "Copper matters.", "attachments": [0], "tests": []}]})
    (hard,), (vague,) = passages.claims_of(root, row["id"]), passages.claims_of(root, soft["id"])
    score = {item["target"]: item["score"] for item in queue(root) if item["kind"] == "claim"}
    assert (score[records.ref(hard)], score[records.ref(vague)]) == (2, 0)  # neither matches a component; depth decides


def test_prompts_do_not_grow_with_the_library(tested):
    seen = {}

    def capture(system, prompt, schema, **options):
        seen["prompt"] = prompt
        raise llm.Declined("stop here")

    for index in range(200):  # a library with many more assumptions than a prompt should carry
        records.append(tested, "assumptions", assumption(id=f"assume-extra-{index}", kind="bridging"))
    test = conflict_test(tested)
    with pytest.raises(llm.Declined):
        worker.propose_resolutions(tested, test, ask=capture)
    shown = worker._assumption_briefs(tested, components=[HEPATIC], named=test["assumptions"])
    assert len(shown) == worker.MAX_ASSUMPTIONS
    assert {a["id"] for a in shown[:len(test["assumptions"])]} == set(test["assumptions"])  # the test's own come first
    assert seen["prompt"].count("assume-extra-") < 2 * worker.MAX_ASSUMPTIONS and len(seen["prompt"]) < 120_000


def test_data_trail_reads_what_is_behind_a_papers_numbers():
    from mech_vivarium import pubmed
    xml = b"""<pmc-articleset><article xmlns:xlink="http://www.w3.org/1999/xlink"><front/><body>
      <sec><title>Results</title><p>Trial NCT03539952 enrolled 12 patients; 2019 samples were run.</p>
        <table-wrap><label>Table 1</label><table><tbody><tr><td>a</td><td>1</td></tr></tbody></table></table-wrap>
        <fig><label>Figure 1</label></fig></sec>
      <sec><title>Data availability</title><p>Proteomics data are in PRIDE under PXD059097; code is at
        <ext-link xlink:href="https://github.com/example/analysis">GitHub</ext-link>.</p></sec>
      <supplementary-material><label>Table S1</label><caption><p>Serum copper per patient</p></caption>
        <media xlink:href="mmc1.xlsx"/></supplementary-material>
    </body></article></pmc-articleset>"""
    trail = pubmed.data_trail(xml)
    assert trail["accessions"] == [{"repository": "ClinicalTrials.gov", "id": "NCT03539952"},
                                   {"repository": "PRIDE/ProteomeXchange", "id": "PXD059097"}]
    assert trail["links"] == ["https://github.com/example/analysis"]
    assert trail["supplementary"] == [{"label": "Table S1", "caption": "Serum copper per patient", "file": "mmc1.xlsx"}]
    assert len(trail["statements"]) == 1 and "PRIDE" in trail["statements"][0]
    assert (trail["tables"], trail["figures"]) == (1, 1)
    assert pubmed.data_trail(b"<pmc-articleset><article><front/></article></pmc-articleset>") is None


def test_a_dataset_is_pinned_by_its_hash(tmp_path):
    from mech_vivarium import datasets
    root = tmp_path / "library"
    described = dict(name="A file", resource="Test", url="http://example.invalid/a", file="a.txt", description="x", columns=[])
    dataset, status = datasets.register(root, "dataset-a", b"one", **described)
    assert status == "new" and datasets.content(root, dataset) == b"one"
    assert datasets.register(root, "dataset-a", b"one", **described)[1] == "unchanged"
    changed, status = datasets.register(root, "dataset-a", b"two", **described)
    assert status == "changed" and changed["version"] == 2
    datasets.cache_path(root, dataset).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="no longer serves"):
        datasets.content(root, dataset)


TRIAL = {
    "protocolSection": {"identificationModule": {"briefTitle": "A trial"}, "conditionsModule": {"conditions": ["Wilson Disease"]},
                        "armsInterventionsModule": {"armGroups": [{"label": "Drug", "description": "the drug"}]}},
    "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [
        {"type": "PRIMARY", "title": "Urinary copper", "timeFrame": "Week 36", "unitOfMeasure": "ug/24 hours",
         "paramType": "MEAN", "dispersionType": "Standard Error",
         "groups": [{"id": "OG000", "title": "Drug Arm"}, {"id": "OG001", "title": "Comparator"}],
         "denoms": [{"counts": [{"groupId": "OG000", "value": "26"}, {"groupId": "OG001", "value": "27"}]}],
         "classes": [{"categories": [{"measurements": [{"groupId": "OG000", "value": "274.5", "spread": "45.59"},
                                                        {"groupId": "OG001", "value": "510.8", "spread": "47.77"}]}]}]},
        {"type": "SECONDARY", "title": "Not posted", "groups": [], "classes": []}]}},
}


def test_trial_results_become_one_passage_per_measure(tmp_path):
    import json
    from mech_vivarium import ctgov
    root = tmp_path / "library"
    actions = ctgov.import_trial(root, "NCT00000001", "copper", get=lambda url: json.dumps(TRIAL).encode())
    assert [a["wrote"] for a in actions] == ["dataset", "passage"]
    passage = records.read_ref(root, "passages", actions[1]["ref"])
    assert passage["text"] == ("ClinicalTrials.gov NCT00000001, primary outcome: Urinary copper, measured at Week 36, in ug/24 hours. "
                               "In the Drug arm (n=26): mean 274.5 (SE 45.59) ug/24 hours. "
                               "In the Comparator arm (n=27): mean 510.8 (SE 47.77) ug/24 hours.")
    attachment = passage["attachments"][0]
    assert attachment["dataset"] == ["dataset-ctgov-nct00000001@v1"] and attachment["query"]["path"].endswith("outcomeMeasures/0")
    assert passage["source"]["reference"] == "clinicaltrials:NCT00000001" and passage["context"]["model"] == "copper"
    assert passage["assumptions"] == ["assume-data-ctgov-posted-results"]
    again = ctgov.import_trial(root, "NCT00000001", "copper", get=lambda url: json.dumps(TRIAL).encode())
    assert [a["status"] for a in again] == ["unchanged", "unchanged"]


def test_an_nhanes_observation_is_a_function_of_the_people_and_the_query():
    import pandas
    from mech_vivarium import nhanes
    people = pandas.DataFrame({
        "RIAGENDR": [1, 1, 1, 1, 2, 2], "RIDAGEYR": [30, 40, 50, 19, 30, 30], "RIDEXPRG": [None, None, None, None, 1, 2],
        "LBXSCU": [100.0, 110.0, 120.0, 500.0, 200.0, 130.0], "DR1DRSTZ": [1, 1, 1, 1, 1, 1],
        "DR1TCOPP": [0.5, 1.0, 2.0, 1.0, 1.0, 1.0]})
    men = nhanes.render(people, {"id": "x", "population": "men", "measure": "LBXSCU"})
    assert men.startswith("NHANES 2011-2016, unweighted, men aged 20 and over (n=3): serum copper was mean 110.0 microgram/dL (SD 10.0), median 110.0")
    thirds = nhanes.render(people, {"id": "x", "population": "men", "measure": "LBXSCU", "thirds_of": ("DR1TCOPP", "dietary copper intake", "mg/day")})
    assert "In the lowest third of dietary copper intake (0.50 to 0.50 mg/day, median 0.50; n=1), serum copper was mean 100.0" in thirds
    pregnancy = nhanes.render(people, {"id": "x", "population": "women 20-44", "measure": "LBXSCU", "split": ("RIDEXPRG == 1", "pregnant", "not pregnant")})
    assert "In those who were pregnant (n=1), serum copper was mean 200.0" in pregnancy
    assert "In those who were not pregnant (n=1), serum copper was mean 130.0" in pregnancy


def test_a_claim_from_a_dataset_has_depth_three():
    from mech_vivarium import passages
    assert passages._depth({"dataset": ["dataset-a@v1"], "where": "dataset"}, "mean 110.0") == 3


def _dialled(perturbation, assumptions=()):
    return {"context": {"conditions": {"perturbation": perturbation}}, "assumptions": list(assumptions)}


def test_an_inherited_defect_moves_to_the_body_wide_dial():
    from mech_vivarium import germline
    gut = {"component": "copper-intestinal-absorption", "parameter": "ATP7A_activity", "factor": 0.05}
    brain = {"component": "copper-brain-copper", "parameter": "ATP7A_activity", "factor": 0.05}
    diet = {"component": "copper-intestinal-absorption", "parameter": "diet_Cu", "factor": 2.0}
    moved, _ = germline.germline_perturbation(_dialled([gut, brain, diet]))
    assert moved == [diet, {"component": "copper-gene-function", "parameter": "ATP7A_germline", "factor": 0.05}]
    # tissues given different factors are not one inherited defect
    assert germline.germline_perturbation(_dialled([gut, {**brain, "factor": 0.5}]))[0] is None
    # a claim about one tissue keeps its tissue dial
    assert germline.germline_perturbation(_dialled([gut], ["assume-bridge-worker-atp7a-required-as-near-knockout"]))[0] is None
    # the uptake fraction stands for CTR1 only where a bridging assumption says so
    uptake = {"component": "copper-intestinal-absorption", "parameter": "f_uptake", "factor": 0.5}
    assert germline.germline_perturbation(_dialled([uptake]))[0] is None
    assert germline.germline_perturbation(_dialled([uptake], ["assume-bridge-worker-his120gln-as-partial-f-uptake"]))[0] == [
        {"component": "copper-gene-function", "parameter": "CTR1_germline", "factor": 0.5}]


def test_an_older_tissue_model_is_made_to_read_the_gene_dial():
    from mech_vivarium import germline
    text = "model m()\n  ATP7B_activity = 1.0;  // dial\n  bile: H -> ; k * ATP7B_activity * H;\nend\n"
    changed = germline.reading_gene_function(text, germline.READS["copper-hepatic-systemic"][:1])
    assert "  ATP7B_activity = 1.0;  // dial\n  ATP7B_function = 1.0;" in changed
    assert "bile: H -> ; k * ATP7B_activity * ATP7B_function * H;" in changed


def test_untestable_claims_are_sorted_by_what_the_model_lacks(root):
    from mech_vivarium.queue import queue
    copper_model(root)
    run_test(root, {**spec("wilson-hepatic-iron"), "claim": UNTESTED})
    other = run_test(root, spec("wilson-hepatic-iron"))["compares"]["claim"].rpartition("@v")[0]
    assert {t["compares"]["claim"].rpartition("@v")[0] for t in worker.unsorted_claims(root, "copper")} >= {UNTESTED, other}

    def ask(system, prompt, schema, **_):
        assert UNTESTED in prompt and "out_of_scope" in prompt
        return {"note": "", "sorted": [
            {"claim": UNTESTED, "need": "", "name": "Liver iron", "kind": "mechanism", "description": "Iron in the liver."},
            {"claim": other, "need": "", "name": "Liver iron", "kind": "mechanism", "description": "Iron in the liver."},
            {"claim": "claim-not-in-the-batch", "need": "", "name": "X", "kind": "tissue", "description": "x"}]}, {"model": "none", "cost_usd": 0.0}

    actions, _, _ = worker.sort_needs(root, "copper", ask)
    assert actions == [{"wrote": "need", "ref": "need-copper-liver-iron@v1", "claims": 2}]
    need = records.read(root, "needs", "need-copper-liver-iron")
    assert need["claims"] == sorted([UNTESTED, other]) and need["kind"] == "mechanism"
    items = [i for i in queue(root) if i["kind"] == "need"]
    assert [(i["category"], i["target"], i["score"]) for i in items] == [(1, "need-copper-liver-iron@v1", 2)]
    assert not {UNTESTED, other} & {t["compares"]["claim"].rpartition("@v")[0] for t in worker.unsorted_claims(root, "copper")}


def test_a_test_compares_two_sets_of_settings(root):
    copper_model(root)
    wilson = {"component": HEPATIC, "parameter": "ATP7B_activity", "factor": 0.05}
    base = spec("wilson-hepatic-copper")
    against_health = run_test(root, base)
    # The same patient as the reference arm: nothing differs, so the ratio is 1.
    same = {**base, "conditions": {**base["conditions"], "reference": [wilson]},
            "comparison": {**base["comparison"], "expected": "unchanged"}}
    against_self = run_test(root, same)
    assert against_self["prediction"]["ratio"] == pytest.approx(1.0) and against_self["outcome"] == "agrees"
    assert against_self["prediction"]["healthy"] == pytest.approx(against_health["prediction"]["perturbed"])
    assert against_self["id"] != against_health["id"]  # a different reference is a different test
    # The same patient earlier: both arms have the disease, the reference is read sooner.
    later = {**base, "conditions": {**base["conditions"], "reference": [wilson], "reference_duration_days": 30.0}}
    over_time = run_test(root, later)
    assert over_time["prediction"]["healthy"] < over_time["prediction"]["perturbed"] and over_time["outcome"] == "agrees"
    assert replay(root, over_time)["reproduces"]


def test_a_setting_can_set_a_value_as_well_as_multiply(root):
    components = [records.read(root, "components", cid) for cid in MODEL]
    by_factor = composite.run(root, components, perturbation=[{"component": INTESTINE, "parameter": "diet_Cu", "factor": 2.0}], duration=30.0, interval=1.0)
    by_value = composite.run(root, components, perturbation=[{"component": INTESTINE, "parameter": "diet_Cu", "value": 2.4}], duration=30.0, interval=1.0)
    assert by_value["perturbed"]["J_absorbed"] == pytest.approx(by_factor["perturbed"]["J_absorbed"])
    both = composite.run(root, components, reference=[{"component": INTESTINE, "parameter": "diet_Cu", "value": 2.4}],
                         perturbation=[{"component": INTESTINE, "parameter": "diet_Cu", "value": 2.4}], duration=30.0, interval=1.0)
    assert both["healthy"] == both["perturbed"]
    assert composite.setting_text({"parameter": "female", "value": 1}) == "female = 1"


def test_a_component_whose_fluxes_mean_nothing_is_refused(root):
    from mech_vivarium import definitions
    claim = records.read(root, "claims", UNTESTED)
    bare = {**brain_component(), "fluxes": []}
    with pytest.raises(ValueError, match="flux brain_in has no definition"):
        worker.build_component(root, MODEL, claim, bare)
    vague = brain_component()
    vague["fluxes"][0]["measured_as"] = " "
    with pytest.raises(ValueError, match="the definition of flux brain_in lacks"):
        worker.build_component(root, MODEL, claim, vague)
    unreadable = brain_component()
    unreadable["fluxes"][1]["readable_as"] = "J_nowhere"
    with pytest.raises(ValueError, match="J_nowhere, which the component neither writes nor reads"):
        worker.build_component(root, MODEL, claim, unreadable)
    brain, actions = worker.build_component(root, MODEL, claim, brain_component())
    assert {"wrote": "definition", "ref": f"definition-{brain['id']}@v1"} in actions
    assert [f["label"] for f in definitions.fluxes_of(root, brain["id"])] == ["into the brain", "leaving the brain"]


def test_fluxes_are_made_readable_without_changing_the_model(root):
    from mech_vivarium import definitions
    described = lambda reaction, name: {"reaction": reaction, "readable_as": name, "label": "x", "meaning": "x", "from": "x", "to": "x",
                                        "units": "mg/day", "measured_as": "x"}
    component = records.read(root, "components", INTESTINE)
    rates = definitions.reactions(composite.model_text(root, component))
    fluxes = [described(reaction, "J_absorbed" if reaction == "export" else f"J_{reaction}") for reaction in rates]
    with pytest.raises(ValueError, match="has no definition"):
        definitions.define(root, INTESTINE, fluxes[:1])
    actions = definitions.define(root, INTESTINE, fluxes)
    new = records.read(root, "components", INTESTINE)
    assert new["version"] == component["version"] + 1 and {"J_uptake", "J_shed"} <= {p["name"] for p in new["outputs"]}
    assert actions[-1] == {"wrote": "definition", "ref": f"definition-{INTESTINE}@v1"}
    result = composite.run(root, [records.read(root, "components", cid) for cid in MODEL], duration=30.0, interval=1.0)["healthy"]
    assert result["J_uptake"] == pytest.approx(result["J_absorbed"] + result["J_shed"], rel=1e-3)  # what is taken up is absorbed or shed
    assert definitions.define(root, INTESTINE, fluxes)[0]["wrote"] == "definition"  # all readable already: no new version


def test_nhanes_observations_by_band_and_by_a_measured_third():
    import pandas
    from mech_vivarium import nhanes
    people = pandas.DataFrame({
        "RIAGENDR": [1] * 6, "RIDAGEYR": [25, 30, 45, 50, 65, 70], "RIDEXPRG": [None] * 6,
        "LBXSCU": [90.0, 100.0, 110.0, 120.0, 130.0, 140.0], "DR1DRSTZ": [2] * 6, "LBXHSCRP": [0.5, 0.6, 1.5, 1.6, 5.0, None]})
    bands = nhanes.render(people, {"id": "x", "population": "men", "measure": "LBXSCU", "bands_of": ("RIDAGEYR", "age", "years", [20, 40, 60, 200])})
    assert "In those aged 20 to 39 (n=2), serum copper was mean 95.0" in bands and "In those aged 60 and over (n=2), serum copper was mean 135.0" in bands
    # a third of a measured value does not need a dietary recall, and people without the measurement are left out
    thirds = nhanes.render(people, {"id": "x", "population": "men", "measure": "LBXSCU", "cycles": "2015-2016",
                                    "thirds_of": ("LBXHSCRP", "serum C-reactive protein", "mg/L")})
    assert thirds.startswith("NHANES 2015-2016, unweighted, men aged 20 and over with a measured serum C-reactive protein (n=5)")


# --- citations and differences ---------------------------------------------

from mech_vivarium import literature

PAPERS = {("111", "abstract"): {"title": "Copper absorption in men", "text": "In six men, 36% of an oral copper dose was absorbed. Shedding was not measured."},
          ("222", "fulltext"): {"title": "Copper in enterocytes", "pmcid": "9", "text": "Table 1 (uptake) :: men :: uptake = 55% of dose\n[Results] Uptake was 55% of the dose in men."}}


def read_paper(root, pmid, where):
    if (pmid, where) not in PAPERS:
        raise LookupError(f"PMID:{pmid} has no {where}")
    return PAPERS[(pmid, where)]


def finding(**overrides):
    return {"key": "a", "target": {"kind": "components", "id": INTESTINE, "part": "parameter:f_uptake"}, "pmid": "111", "where": "abstract",
            "quote": "36% of an oral copper dose was absorbed", "says": "Men absorbed 36% of an oral dose.", "relation": "differs",
            "source_value": "0.36", "model_value": "0.6 taken up, 0.5 absorbed", "evidence_source": "HUMAN_CLINICAL", **overrides}


def test_a_citation_is_a_checked_quote_tied_to_a_part_of_the_model(root):
    citation, actions = literature.cite(root, finding(), None, "hand", read_paper)
    passage = records.read_ref(root, "passages", citation["passage"])
    assert passage["text"] == "36% of an oral copper dose was absorbed" and passage["source"]["reference"] == "PMID:111"
    assert passage["attachments"][0]["cited_for"] == f"components/{INTESTINE}#parameter:f_uptake"
    assert citation["target"] == {"kind": "components", "id": INTESTINE, "part": "parameter:f_uptake"} and citation["relation"] == "differs"
    assert [a["wrote"] for a in actions] == ["passage", "citation"]
    assert literature.cite(root, finding(), None, "hand", read_paper)[1] == []  # the same again writes nothing
    full = finding(pmid="222", where="fulltext", quote="Table 1 (uptake) :: men :: uptake = 55% of dose", relation="supports")
    assert records.read_ref(root, "passages", literature.cite(root, full, None, "hand", read_paper)[0]["passage"])["attachments"][0]["where"] == "table"


def test_a_stored_passage_can_be_cited_without_a_paper(root):
    """An observation computed from a dataset, or an earlier quote, is cited by naming the passage."""
    stored = records.read_ref(root, "passages", literature.cite(root, finding(), None, "hand", read_paper)[0]["passage"])
    by_passage = {key: value for key, value in finding(relation="basis", target={"kind": "assumptions", "id": UNREGULATED}).items()
                  if key not in ("pmid", "where", "quote")}
    citation, actions = literature.cite(root, {**by_passage, "passage": stored["id"]}, None, "hand", read_paper)
    assert citation["passage"] == records.ref(stored) and citation["relation"] == "basis" and [a["wrote"] for a in actions] == ["citation"]
    with pytest.raises(ValueError, match="not both"):
        literature.cite(root, {**finding(), "passage": stored["id"]}, None, "hand", read_paper)
    with pytest.raises(KeyError):
        literature.cite(root, {**by_passage, "passage": "passage-none"}, None, "hand", read_paper)


@pytest.mark.parametrize("change, message", [
    ({"quote": "40% of an oral copper dose was absorbed"}, "not word for word"),
    ({"quote": "36% of an oral"}, "too short"),
    ({"target": {"kind": "components", "id": INTESTINE, "part": "parameter:no_such"}}, "has no parameter"),
    ({"target": {"kind": "assumptions", "id": UNREGULATED, "part": "parameter:f_uptake"}}, "of a component"),
    ({"target": {"kind": "tests", "id": "x"}}, "a target is"),
    ({"relation": "proves"}, "relation must be"),
])
def test_a_citation_that_cannot_be_checked_is_not_written(root, change, message):
    with pytest.raises(ValueError, match=message):
        literature.cite(root, finding(**change), None, "hand", read_paper)
    assert not list((root / "citations").glob("*")) and not [p for p in records.latest(root, "passages") if p["source"]["reference"] == "PMID:111"]


def test_a_paper_with_no_text_to_check_against_cannot_be_cited(root):
    with pytest.raises(LookupError):
        literature.cite(root, finding(where="fulltext"), None, "hand", read_paper)


def test_findings_are_recorded_together_and_the_bad_ones_turned_away(root):
    difference = {"id": "absorbed fraction", "target": {"kind": "components", "id": INTESTINE, "part": "parameter:f_uptake"}, "kind": "value",
                  "model": "Half of dietary copper is absorbed.", "literature": "36% of an oral dose is absorbed.", "cites": ["a"], "size": "1.4 times"}
    file = {"citations": [finding(), finding(key="b", quote="Shedding was measured in all of them.", relation="supports"),
                          finding(key="c", target={"kind": "assumptions", "id": UNREGULATED}, relation="supports", quote="Shedding was not measured.")],
            "differences": [difference, {**difference, "id": "rests on a bad one", "cites": ["b"]}, {**difference, "id": "wrong relation", "cites": ["c"]}]}
    actions, rejected = literature.ingest(root, file, "hand", read_paper)
    assert sorted(a["wrote"] for a in actions) == ["citation", "citation", "difference", "passage", "passage"]
    assert [(r.get("citation") or r.get("difference")) for r in rejected] == ["b", "rests on a bad one", "wrong relation"]
    (written,) = records.latest(root, "differences")
    assert written["id"] == "difference-absorbed-fraction" and written["standing"] == "open" and len(written["citations"]) == 1
    assert literature.ingest(root, {"citations": file["citations"][:1], "differences": [difference]}, "hand", read_paper) == ([], [])
    # A citation that reports a difference and belongs to no difference is written and reported.
    lone = finding(key="d", quote="Shedding was not measured.")
    _, rejected = literature.ingest(root, {"citations": [lone]}, "hand", read_paper)
    assert "belongs to no difference" in rejected[0]["why"]
    found = literature.coverage(root, [INTESTINE])[INTESTINE]
    assert "f_uptake" in found["cited"] and "k_shed" in found["uncited"] and found["differs"] == ["parameter:f_uptake"]
    with pytest.raises(ValueError, match="needs an explanation"):
        literature.differ(root, {**difference, "id": "x", "standing": "explained"}, {"a": records.latest(root, "citations")[0]}, "hand")


def test_lines_of_a_full_text_are_found_by_pattern():
    text = "one\ntwo copper\nthree\nfour\nfive Copper"
    assert literature.matching_lines(text, "copper") == ["two copper", "five Copper"]
    assert literature.matching_lines(text, "two", around=1) == ["one", "two copper", "three"]


def test_proteins_are_named_on_fluxes_without_changing_the_component(root):
    from mech_vivarium import definitions
    before = records.versions(root, "components", HEPATIC)
    fluxes = [{"reaction": name, "readable_as": "J_biliary", "label": name, "meaning": "m", "from": "a", "to": "b", "units": "mg/day", "measured_as": "x"}
              for name in definitions.reactions(composite.model_text(root, records.read(root, "components", HEPATIC)))]
    definitions.record(root, HEPATIC, fluxes)
    protein = {"gene": "ATP7B", "name": "copper-transporting ATPase 2", "role": "pumps copper into bile"}
    written = definitions.name_proteins(root, HEPATIC, {"bile": [protein]})
    assert next(f for f in written["fluxes"] if f["reaction"] == "bile")["carried_out_by"] == [protein]
    assert "carried_out_by" not in next(f for f in written["fluxes"] if f["reaction"] != "bile")
    assert records.versions(root, "components", HEPATIC) == before
    assert definitions.name_proteins(root, HEPATIC, {"bile": [protein]}) is None
    with pytest.raises(ValueError, match="no defined flux"):
        definitions.name_proteins(root, HEPATIC, {"nothing": [protein]})
    with pytest.raises(ValueError, match="gene, name, role"):
        definitions.name_proteins(root, HEPATIC, {"bile": [{"gene": "ATP7B"}]})



def test_a_full_text_someone_obtained_is_kept_and_checked_against_the_title(tmp_path):
    """A paper with no open full text can be added from a file; a file under the wrong number is turned away."""
    from mech_vivarium import literature
    root = tmp_path / "library"
    (root / "components").mkdir(parents=True)
    cache = literature._cache(root)
    (cache / "111.abstract.json").write_text(json.dumps({"title": "Biliary copper excretion in the cholestatic rat", "text": "An abstract."}))
    (cache / "111.fulltext.json").write_text(json.dumps({"title": "x", "text": "", "pmcid": None}))  # looked for, not open
    with pytest.raises(LookupError):
        literature.paper(root, "111", "fulltext")
    body = " ".join(["Copper output fell to a tenth within two days of ligation."] * 60)
    right, wrong = tmp_path / "right.txt", tmp_path / "wrong.txt"
    right.write_text("Biliary copper excretion\nin the cholestatic rat\n\n" + body)
    wrong.write_text("Zinc absorption in the pig\n\n" + body)
    with pytest.raises(ValueError, match="does not look like PMID:111"):
        literature.add_fulltext(root, "111", wrong)
    kept = literature.add_fulltext(root, "PMID:111", right)
    assert kept["added_from"] == "right.txt"
    assert "fell to a tenth within two days" in literature.paper(root, "111", "fulltext")["text"]
    # An open full text is not replaced by text taken out of a file.
    (cache / "222.abstract.json").write_text(json.dumps({"title": "Biliary copper excretion in the cholestatic rat", "text": "An abstract."}))
    (cache / "222.fulltext.json").write_text(json.dumps({"title": "x", "text": "The open text with its tables whole.", "pmcid": "PMC1"}))
    assert literature.add_fulltext(root, "222", right)["added_from"] is None
    assert literature.paper(root, "222", "fulltext")["text"] == "The open text with its tables whole."
    short = tmp_path / "short.txt"
    short.write_text("Biliary copper excretion in the cholestatic rat")
    with pytest.raises(ValueError, match="only 7 words"):
        literature.add_fulltext(root, "111", short)


def test_tables_of_an_open_full_text_are_put_back_in_rows_and_columns(tmp_path):
    from mech_vivarium import literature
    text = "\n".join([
        "Table 1 (Copper absorbed; by intake.) :: Low :: Absorbed, mg = 0.38; Lost = 0.45; Note = fed; then fasted",
        "Table 1 (Copper absorbed; by intake.) :: High :: Absorbed, mg = 0.94",
        "Table 2 (Status after six weeks) :: Serum copper :: Mean = 15.5; SD = 2.2; Mean = 13.9; SD = 1.7",
        "Table 2 (Status after six weeks) :: Caeruloplasmin :: Mean = 0.28; Mean = 0.23; SD = 0.07",
        "[Results] Absorption was 0.38 mg at the low intake :: and nothing here is a table."])
    source = {"title": "Copper at three intakes", "text": text, "pmcid": "PMC77"}
    found = literature.tables(tmp_path, "PMID:5", read=lambda root, pmid, where: source)
    first, second = found["tables"]
    assert (first["label"], first["caption"], first["columns"]) == ("Table 1", "Copper absorbed; by intake.", ["Absorbed, mg", "Lost", "Note"])
    assert [(row["name"], row["cells"], row["aligned"]) for row in first["rows"]] == [
        ("Low", ["0.38", "0.45", "fed; then fasted"], True), ("High", ["0.94", "", ""], True)]
    # Column names repeat and a cell is missing: which one cannot be told, so the row is not put in columns.
    assert second["columns"] == ["Mean", "SD", "Mean", "SD"] and second["rows"][0]["cells"] == ["15.5", "2.2", "13.9", "1.7"]
    assert second["rows"][1] == {"name": "Caeruloplasmin", "cells": ["Mean = 0.28", "Mean = 0.23", "SD = 0.07"], "aligned": False,
                                 "quote": "Table 2 (Status after six weeks) :: Caeruloplasmin :: Mean = 0.28; Mean = 0.23; SD = 0.07"}
    printed = literature.render_tables(found, quotes=True)
    assert printed[:2] == ["Copper at three intakes", "PMID:5, open full text, PMC77"]
    assert "     | Absorbed, mg | Lost | Note" in printed and "Low  | 0.38         | 0.45 | fed; then fasted" in printed and "High | 0.94         |      |" in printed
    assert any(line.startswith("Caeruloplasmin | NOT IN COLUMNS") for line in printed)
    # Every row comes with a quote, and the quote is in the paper word for word.
    quotes = [line.removeprefix("    quote: ") for line in printed if line.startswith("    quote: ")]
    assert len(quotes) == 4 and all(literature.in_paper(source, quote) == "table" for quote in quotes)
    assert literature.render_tables(found, only="table 2")[3] == "Table 2. Status after six weeks"
    with pytest.raises(LookupError, match="has no 'Table 9'; it has"):
        literature.render_tables(found, only="Table 9")
    with pytest.raises(LookupError, match="no tables found"):
        literature.tables(tmp_path, "5", read=lambda root, pmid, where: {**source, "text": text.split("\n")[-1]})
    with pytest.raises(LookupError, match="as running text only"):
        literature.tables(tmp_path, "5", read=lambda root, pmid, where: {"title": "t", "text": text, "pmcid": None, "added_from": "old.pdf"})


def one_page_pdf(placed: list[tuple[int, int, str]]) -> bytes:
    """A one-page PDF in a fixed-width face with each piece of text set where it says, as ``(x, y, text)``."""
    stream = "BT /F1 9 Tf\n" + "".join(f"1 0 0 1 {x} {y} Tm ({text}) Tj\n" for x, y, text in placed) + "ET"
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    out += (f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
            + f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF\n")
    return out.encode("latin-1")


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="reading a PDF needs pdftotext (poppler)")
def test_a_table_in_a_pdf_keeps_its_rows_and_a_row_can_be_quoted(root, tmp_path):
    """Read as running text a table comes out a column at a time; the page set out as printed is kept beside it for tables."""
    cache = literature._cache(root)
    (cache / "111.abstract.json").write_text(json.dumps({"title": "Biliary copper excretion in the cholestatic rat", "text": "An abstract."}))
    prose = [f"Copper output fell to a tenth within two days of ligation in rat {number}." for number in range(40)]
    rows = [["Table 2. Copper absorbed at three intakes"], ["", "Low", "Medium", "High"], ["Apparent absorption"],
            ["  mg/d", "0.38", "0.72", "0.94"], ["Endogenous loss (mg/d)", "0.45", "0.81", "2.46"]]
    placed = [(72, 760, "Biliary copper excretion in the cholestatic rat"), *[(72, 740 - 11 * index, line) for index, line in enumerate(prose)]]
    placed += [(470, 740 - 11 * index, f"Bile flow was {index} ml.") for index in range(40)]  # a second column of the page
    placed += [(72 if not column else 200 + 70 * column, 240 - 12 * index, cell) for index, row in enumerate(rows) for column, cell in enumerate(row) if cell]
    file = tmp_path / "rat.pdf"
    file.write_bytes(one_page_pdf(placed))
    kept = literature.add_fulltext(root, "111", file)
    assert "0.38 0.72 0.94" not in passages.squash(kept["text"])  # the running text has lost the row
    (table,) = literature.tables(root, "111")["tables"]
    assert (table["label"], table["caption"]) == ("Table 2", "Copper absorbed at three intakes")
    assert [line.split() for line in table["lines"][1:]] == [["Low", "Medium", "High"], ["Apparent", "absorption"], ["mg/d", "0.38", "0.72", "0.94"],
                                                            ["Endogenous", "loss", "(mg/d)", "0.45", "0.81", "2.46"]]
    printed = literature.render_tables(literature.tables(root, "111"), quotes=True)
    assert "    quote: Endogenous loss (mg/d) 0.45 0.81 2.46" in printed

    # A row is quoted as its line, or with the heading over it; the citation is checked against the page as printed.
    cited = finding(pmid="111", where="fulltext", quote="Apparent absorption mg/d 0.38 0.72 0.94", relation="context")
    citation, _ = literature.cite(root, cited, None, "hand")
    passage = records.read_ref(root, "passages", citation["passage"])
    assert passage["text"] == "Apparent absorption mg/d 0.38 0.72 0.94" and passage["attachments"][0]["where"] == "table"
    with pytest.raises(ValueError, match="not word for word"):
        literature.cite(root, {**cited, "quote": "Apparent absorption mg/d 0.38 0.72 0.49"}, None, "hand")
    # Lines of the page outside a table are not joined: only the running text speaks for prose.
    joined = "two days of ligation in rat 7. Bile flow was 7 ml."
    assert joined in passages.squash(kept["layout"]) and joined not in passages.squash(kept["text"]) and literature.in_paper(kept, joined) is None
    assert literature.in_paper(kept, "Copper output fell to a tenth within two days of ligation in rat 7.") == "text"


def test_a_history_that_does_not_end_on_a_step_is_refused(root):
    """A history must be a whole number of its intervals, or what follows it would start up to one interval early."""
    components = [records.read(root, "components", INTESTINE), records.read(root, "components", HEPATIC)]
    with pytest.raises(ValueError, match="not a whole number"):
        composite.run(root, components, duration=1.0, interval=0.1, history=(3650, 30.0))
    composite.run(root, components, duration=1.0, interval=0.1, history=(3600, 30.0))


# --- predictions -----------------------------------------------------------

from mech_vivarium import predictions


def predicting(root, **overrides):
    """A library with a model record, and a prediction about Wilson disease in it."""
    if not records.versions(root, "models", "copper"):
        records.append(root, "models", {"id": "copper", "name": "Copper", "components": [INTESTINE, HEPATIC], "created": "2026-12-28"})
    return {"id": "prediction-wilson-liver", "statement": "With ATP7B at a twentieth, liver copper is several times normal.", "kind": "perturbation",
            "runs": [{"name": "wilson", "perturbation": WILSON, "duration_days": 3650.0, "interval_days": 10.0}],
            "readings": [{"name": "liver copper over healthy", "units": "ratio", "run": "wilson", "observable": "Cu_hepatocyte",
                          "over": {"run": "wilson", "arm": "healthy", "observable": "Cu_hepatocyte"}}],
            "standing": "open", "rests_on": [], "test": "Measure liver copper.", **overrides}


def test_a_prediction_is_stored_with_what_the_model_gave(root):
    written = predictions.record(root, "copper", predicting(root), "hand")
    result = composite.run(root, [records.read(root, "components", c) for c in (INTESTINE, HEPATIC)], perturbation=WILSON, duration=3650.0, interval=10.0)
    assert written["readings"][0]["predicted"] == pytest.approx(result["perturbed"]["Cu_hepatocyte"] / result["healthy"]["Cu_hepatocyte"])
    assert written["readings"][0]["predicted"] > 2 and written["model"] == "copper" and written["version"] == 1
    assert [r["moved"] for r in predictions.current(root, written)] == [False]
    # the literature catching up with it is the next version of the same record
    again = predictions.record(root, "copper", predicting(root, standing="known", literature="Measured in patients."), "reader")
    assert again["version"] == 2 and again["standing"] == "known"


def test_a_prediction_that_the_model_no_longer_makes_is_found(root):
    written = predictions.record(root, "copper", predicting(root), "hand")
    stale = records.append(root, "predictions", {**{k: v for k, v in written.items() if k != "version"},
                                                 "readings": [{**written["readings"][0], "predicted": 1.0}]})
    assert [r["moved"] for r in predictions.current(root, stale)] == [True]


@pytest.mark.parametrize("change, message", [
    ({"kind": "guess"}, "kind must be"),
    ({"standing": "true"}, "standing must be"),
    ({"kind": "assumption"}, "names what it rests on"),
    ({"rests_on": ["assumptions/assume-none"]}, "assume-none"),
    ({"runs": []}, "distinct names"),
    ({"readings": []}, "at least one"),
    ({"readings": [{"name": "x", "units": "mg", "run": "other", "observable": "Cu_hepatocyte"}]}, "names a run"),
    ({"readings": [{"name": "x", "units": "mg", "run": "wilson", "observable": "no_such"}]}, "writes no"),
    ({"guess": 1}, "unknown"),
])
def test_a_prediction_that_cannot_be_worked_out_is_not_written(root, change, message):
    with pytest.raises((ValueError, KeyError, FileNotFoundError), match=message):
        predictions.record(root, "copper", predicting(root, **change), "hand")
    assert not records.versions(root, "predictions", "prediction-wilson-liver")


def test_a_prediction_can_be_cited(root):
    predictions.record(root, "copper", predicting(root), "hand")
    citation, _ = literature.cite(root, finding(target={"kind": "predictions", "id": "prediction-wilson-liver"}, relation="supports"), None, "reader", read_paper)
    assert citation["target"] == {"kind": "predictions", "id": "prediction-wilson-liver"}


# --- pull requests: outcomes against a base, and what a reviewer is given ----

from mech_vivarium import review as pull_requests


def test_outcomes_of_a_branch_are_compared_with_its_base(root):
    wilson = run_test(root, spec("wilson-hepatic-copper"))
    base = pull_requests.outcomes(root)
    assert base[wilson["id"]]["outcome"] == wilson["outcome"] and base[wilson["id"]]["observable"] == "Cu_hepatocyte"
    head = {**base, wilson["id"]: {**base[wilson["id"]], "outcome": "disagrees_unresolved", "ratio": 1.0}, "test-new": {**base[wilson["id"]], "outcome": "agrees"}}
    diff = pull_requests.outcome_diff(base, head)
    assert [c["test"] for c in diff["newly_disagreeing"]] == [wilson["id"]] and diff["newly_agreeing"] == []
    assert diff["added"] == ["test-new"] and diff["removed"] == []
    assert diff["counts"]["head"] == {"tests": len(base) + 1, "agree": diff["counts"]["base"]["agree"]}
    text = pull_requests.diff_markdown(diff, head)
    assert "Newly disagreeing" in text and wilson["id"] in text and "test-new" in text


def test_a_reviewer_is_given_the_records_and_not_the_builders_account(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    component = tmp_path / "library" / "components" / "c"
    component.mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    record = {"id": "c", "version": 1, "name": "C", "description": "First.", "inputs": [], "outputs": [{"name": "x"}],
              "parameters": [{"name": "k", "units": "1/day", "basis": "A guess."}]}
    (component / "v1.yaml").write_text(yaml.safe_dump(record))
    (component / "v1.ant").write_text("model c()\n  k = 1;\nend\n")
    git("add", "-A"); git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "work")
    (component / "v2.yaml").write_text(yaml.safe_dump({**record, "version": 2, "description": "Second: k from a paper.",
                                                       "parameters": [{"name": "k", "units": "1/day", "basis": "2 per day (PMID:1)."}]}))
    (component / "v2.ant").write_text("model c()\n  k = 2;\nend\n")
    (tmp_path / "docs" / "overnight-log.md").write_text("I chose 2 because the fit looked better.\n")
    git("add", "-A"); git("commit", "-q", "-m", "why I did it: the secret reasoning")
    packet = pull_requests.packet(tmp_path, "main", "work")
    assert "-  k = 1;" in packet and "+  k = 2;" in packet and "2 per day (PMID:1)." in packet and "Second: k from a paper." in packet
    assert "fit looked better" not in packet and "secret reasoning" not in packet


# --- amending records without changing a model -------------------------------

from mech_vivarium.changes import amend


def test_an_amendment_corrects_the_record_and_leaves_the_model(root):
    before = records.read(root, "components", HEPATIC)
    name = before["parameters"][0]["name"]
    written = amend(root, {"reason": "A review found the basis misstated.", "components": [
        {"id": HEPATIC, "description": "Says what the model does.", "bases": {name: "What it really rests on."}}]})
    after = records.read(root, "components", HEPATIC)
    assert [w["wrote"] for w in written] == ["component"] and after["version"] == before["version"] + 1
    assert after["description"] == "Says what the model does." and after["parameters"][0]["basis"] == "What it really rests on."
    assert composite.model_text(root, after) == composite.model_text(root, before) and after["parameters"][1:] == before["parameters"][1:]
    with pytest.raises(ValueError, match="no parameters"):
        amend(root, {"reason": "r", "components": [{"id": HEPATIC, "bases": {"no_such": "x"}}]})
    with pytest.raises(ValueError, match="has a reason"):
        amend(root, {"components": [{"id": HEPATIC, "description": "x"}]})


def test_a_sum_of_pools_can_be_cited_as_a_pool(root, monkeypatch):
    """When one pool is split in two and the old name becomes their sum, citations about the old pool stay valid."""
    text = "model m()\n  species a in c; species b in c; species x in c;\n  both := a + b;\n  scaled := 2 * a + b;\n  with_other := a + k;\nend\n"
    monkeypatch.setattr(literature.composite, "model_text", lambda root, component: text)
    assert literature._summed_pools(root, {}, {"a", "b", "x"}) == {"both"}


def test_two_parameters_that_differ_only_in_case_do_not_share_an_assumption(root):
    from mech_vivarium.changes import parameter_assumption_id
    component = records.read(root, "components", HEPATIC)
    plain = parameter_assumption_id(root, component, "k_demo")
    assert plain == f"assume-param-{HEPATIC}-k-demo" and parameter_assumption_id(root, component, "K_demo") == plain  # nobody holds it yet
    records.append(root, "assumptions", assumption(id=plain, kind="parameter", parameter={"component": HEPATIC, "name": "k_demo", "value": 1.0, "units": "1/day"}))
    assert parameter_assumption_id(root, component, "k_demo") == plain
    assert parameter_assumption_id(root, component, "K_demo") == plain + "-capital"


def test_a_run_without_a_history_takes_its_last_step(root):
    """Steps that should add up to the run's length can overshoot it by a rounding error, and a process takes a step only
    if it ends by the end of the run. The run is asked for a sliver more than its length, so the last step is taken."""
    components = [records.read(root, "components", INTESTINE), records.read(root, "components", HEPATIC)]
    interval = 10 / 1440 / 24
    arms = composite.run(root, components, perturbation=WILSON, duration=24 * interval, interval=interval)
    # One step short would leave the processes at 23 intervals: read the time each has reached.
    document = composite.build_document(root, components, WILSON, (), interval, ())
    whole = composite.Composite({"state": document}, core=composite.make_core())
    whole.run(24 * interval + interval * composite.SLACK)
    assert whole.state["perturbed"]["observables"]["Cu_hepatocyte"] == arms["perturbed"]["Cu_hepatocyte"]
    short = composite.Composite({"state": composite.build_document(root, components, WILSON, (), interval, ())}, core=composite.make_core())
    short.run(23 * interval + interval * composite.SLACK)
    assert short.state["perturbed"]["observables"]["Cu_hepatocyte"] != arms["perturbed"]["Cu_hepatocyte"]


# --- readings: what a record says the model gives, worked out and not written down ---

from mech_vivarium import readings as model_readings


def test_a_citation_can_carry_a_reading_and_a_changed_model_is_found_out(root):
    predicting(root)  # makes the model record
    run = {"name": "wilson", "perturbation": WILSON, "duration_days": 3650.0, "interval_days": 10.0}
    name = records.read(root, "components", HEPATIC)["parameters"][0]["name"]
    cited = finding(relation="supports", runs=[run], readings=[
        {"name": "liver copper over healthy", "units": "ratio", "run": "wilson", "observable": "Cu_hepatocyte", "over": {"run": "wilson", "arm": "healthy", "observable": "Cu_hepatocyte"}},
        {"name": "a parameter", "units": "as in the model", "component": HEPATIC, "parameter": name}])
    citation, _ = literature.cite(root, cited, "copper", "hand", read_paper)
    liver, parameter = citation["readings"]
    assert citation["read_from"] == "copper" and liver["value"] > 2
    assert parameter["value"] == composite.parameter_value(root, records.read(root, "components", HEPATIC), name)
    found = model_readings.stale(root, "copper")
    assert [f["moved"] for f in found] == [False, False] and {f["record"] for f in found} == {records.ref(citation)}
    assert literature.cite(root, cited, "copper", "hand", read_paper)[1] == []  # the same again writes nothing

    accept(root, {"id": "proposal-x", "reason": "r", "changes": [{"component": HEPATIC, "parameter": name, "value": 3 * parameter["value"]}]})
    after = {f["name"]: f for f in model_readings.stale(root, "copper")}
    assert after["a parameter"]["moved"] and after["a parameter"]["now"] == pytest.approx(3 * parameter["value"])

    with pytest.raises(ValueError, match="need the model"):
        literature.cite(root, finding(pmid="222", where="fulltext", quote="Table 1 (uptake) :: men :: uptake = 55% of dose", runs=[run], readings=cited["readings"][:1]), None, "hand", read_paper)
    with pytest.raises(ValueError, match="names a run"):
        literature.cite(root, {**cited, "readings": [{"name": "x", "units": "mg", "run": "other", "observable": "Cu_hepatocyte"}]}, "copper", "hand", read_paper)


def test_a_reading_can_be_taken_at_a_time_within_a_run_in_periods(root):
    predicting(root)  # makes the model record
    periods = [{"days": 1000.0, "interval_days": 25.0}, {"days": 500.0, "interval_days": 10.0, "perturbation": [{"component": HEPATIC, "parameter": "k_urine", "factor": 30.0}]}]
    run = {"name": "treated", "perturbation": WILSON, "periods": periods}
    liver = {"name": "liver", "units": "mg", "run": "treated", "observable": "Cu_hepatocyte"}
    readings = [liver, {**liver, "name": "before", "at_days": 1000.0},
                {**liver, "name": "fall", "units": "ratio", "over": {"run": "treated", "observable": "Cu_hepatocyte", "at_days": 1000.0}}]
    end, before, fall = (reading["value"] for reading in model_readings.with_values(root, "copper", [run], readings))
    assert end < 0.9 * before and fall == pytest.approx(end / before)
    alone = composite.run(root, model_readings.model_components(root, "copper"), perturbation=WILSON, duration=1000.0, interval=25.0)
    assert before == pytest.approx(alone["perturbed"]["Cu_hepatocyte"], rel=1e-9)
    single = {"name": "one", "perturbation": WILSON, "duration_days": 1000.0, "interval_days": 25.0}
    for runs, reading, problem in (([single], {**liver, "run": "one", "at_days": 500.0}, "at_days is for a run stated as periods"),
                                   ([run], {**liver, "at_days": 1005.0}, "end of a coupling interval"),
                                   ([{**run, "duration_days": 5.0, "interval_days": 1.0}], liver, "either duration_days and interval_days or periods"),
                                   ([{**run, "history_days": 5.0}], liver, "either duration_days and interval_days or periods"),
                                   ([{"name": "treated", "duration_days": 5.0}], liver, "either duration_days and interval_days or periods")):
        with pytest.raises(ValueError, match=problem):
            model_readings.check_shape(runs, [reading])


def test_a_templated_record_restates_itself_when_the_model_moves(root):
    predicting(root)
    name = records.read(root, "components", HEPATIC)["parameters"][0]["name"]
    reading = {"name": "the rate", "units": "1/day", "component": HEPATIC, "parameter": name, "measured": 2.0}
    templated, _ = literature.cite(root, finding(relation="supports", readings=[reading], templates={
        "model_value": "the rate is {v[0]:.3g} per day", "comparable": "model over measured {r[0]:.2f}; measured {m[0]:g}"}), "copper", "hand", read_paper)
    value = templated["readings"][0]["value"]
    assert templated["model_value"] == f"the rate is {value:.3g} per day" and templated["comparable"] == f"model over measured {value / 2:.2f}; measured 2"
    plain, _ = literature.cite(root, finding(pmid="222", where="fulltext", quote="Table 1 (uptake) :: men :: uptake = 55% of dose", relation="supports",
                                             model_value="the rate, in words", readings=[reading]), "copper", "hand", read_paper)
    assert model_readings.restate(root, "copper") == {"restated": [], "by_hand": []}  # nothing has moved

    accept(root, {"id": "proposal-x", "reason": "r", "changes": [{"component": HEPATIC, "parameter": name, "value": 3 * value}]})
    done = model_readings.restate(root, "copper")
    assert done["by_hand"] == [records.ref(plain)] and len(done["restated"]) == 1
    after = records.read(root, "citations", templated["id"])
    assert after["version"] == templated["version"] + 1 and after["model_value"] == f"the rate is {3 * value:.3g} per day"
    assert [f["moved"] for f in model_readings.stale(root, "copper") if f["record"] == records.ref(after)] == [False]
    with pytest.raises(ValueError, match="does not fit its readings"):
        literature.cite(root, finding(readings=[reading], templates={"model_value": "{v[3]}"}), "copper", "hand", read_paper)
    with pytest.raises(ValueError, match="templates may be given for"):
        literature.cite(root, finding(readings=[reading], templates={"says": "{v[0]}"}), "copper", "hand", read_paper)


def test_a_difference_follows_its_citations(root):
    """A restated citation leaves the difference naming its old version; one that comes to support the model is dropped."""
    first, _ = literature.cite(root, finding(), None, "hand", read_paper)
    second, _ = literature.cite(root, finding(pmid="222", where="fulltext", quote="Table 1 (uptake) :: men :: uptake = 55% of dose"), None, "hand", read_paper)
    difference, _ = literature.differ(root, {"id": "uptake", "target": first["target"], "kind": "value", "model": "m", "literature": "l", "cites": ["a", "b"]}, {"a": first, "b": second}, "hand")
    assert literature.difference_faults(root) == []
    restated, _ = literature.cite(root, finding(model_value="said again"), None, "hand", read_paper)
    turned, _ = literature.cite(root, finding(pmid="222", where="fulltext", quote="Table 1 (uptake) :: men :: uptake = 55% of dose", relation="supports"), None, "hand", read_paper)
    fault, = literature.difference_faults(root)
    assert fault["old_versions"] == [records.ref(first), records.ref(second)] and fault["no_longer_differs"] == [records.ref(turned)]
    assert literature.refresh_differences(root)["emptied"] == []
    assert records.read(root, "differences", difference["id"])["citations"] == [records.ref(restated)] and literature.difference_faults(root) == []
    literature.cite(root, finding(relation="context"), None, "hand", read_paper)
    assert literature.refresh_differences(root) == {"refreshed": [], "emptied": [records.ref(records.read(root, "differences", difference["id"]))]}


# --- conditions and phenotype rules ---------------------------------------------

import os

from mech_vivarium import datasets, hpo, mondo, phenotypes

HPO_HEADER = "#description: test\n" + "\t".join(hpo.COLUMNS) + "\n"
# A small ontology: copper terms under metabolism, one liver term, one sign nothing in the model reads.
ONTOLOGY = """format-version: 1.2

[Term]
id: HP:0000118
name: Phenotypic abnormality

[Term]
id: HP:0001939
name: Abnormality of metabolism/homeostasis
is_a: HP:0000118 ! Phenotypic abnormality

[Term]
id: HP:0010836
name: Abnormal circulating copper concentration
is_a: HP:0001939 ! Abnormality of metabolism/homeostasis

[Term]
id: HP:0011967
name: Decreased circulating copper concentration
is_a: HP:0010836 ! Abnormal circulating copper concentration

[Term]
id: HP:0032254
name: Elevated circulating copper concentration
is_a: HP:0010836 ! Abnormal circulating copper concentration

[Term]
id: HP:0010839
name: Increased urinary copper concentration
is_a: HP:0001939 ! Abnormality of metabolism/homeostasis

[Term]
id: HP:0025031
name: Abnormality of the digestive system
is_a: HP:0000118 ! Phenotypic abnormality

[Term]
id: HP:0001392
name: Abnormality of the liver
is_a: HP:0025031 ! Abnormality of the digestive system

[Term]
id: HP:0025321
name: Copper accumulation in liver
is_a: HP:0001392 ! Abnormality of the liver

[Term]
id: HP:0001394
name: Cirrhosis
is_a: HP:0001392 ! Abnormality of the liver

[Term]
id: HP:0000707
name: Abnormality of the nervous system
is_a: HP:0000118 ! Phenotypic abnormality

[Term]
id: HP:0001337
name: Tremor
is_a: HP:0000707 ! Abnormality of the nervous system

[Term]
id: HP:0000001
name: Gone
is_obsolete: true

[Typedef]
id: part_of
name: part of
"""


def hpoa(*rows):
    """An annotation file; each row is (disease, term, then any of qualifier, frequency, onset, sex, aspect by name)."""
    lines = []
    for disease, term, *more in rows:
        cells = {"database_id": disease, "disease_name": "A disease", "hpo_id": term, "aspect": "P", **(more[0] if more else {})}
        lines.append("\t".join(cells.get(column, "") for column in hpo.COLUMNS))
    return HPO_HEADER + "\n".join(lines) + "\n"


MONDO_HEADER = "# curie_map:\n#   MONDO: http://purl.obolibrary.org/obo/MONDO_\nsubject_id\tsubject_label\tpredicate_id\tobject_id\tobject_label\tmapping_justification\n"
MONDO_FILES = {"mondo_exactmatch_omim.sssom.tsv": MONDO_HEADER + "MONDO:0010200\tWilson disease\tskos:exactMatch\tOMIM:277900\twilson disease\tsemapv:ManualMappingCuration\n"
                                                  "MONDO:0008713\tacrodermatitis enteropathica\tskos:exactMatch\tOMIM:201100\tacrodermatitis enteropathica, zinc-deficiency type\tsemapv:ManualMappingCuration\n",
               "mondo_exactmatch_orphanet.sssom.tsv": MONDO_HEADER + "MONDO:0000001\tdisease\tskos:exactMatch\tOrphanet:377788\tdisease\tsemapv:ManualMappingCuration\n"}


def with_hpo(root, annotations, mondo_files=MONDO_FILES, ontology=None):
    """A library with an HPO release and MONDO's mapping files recorded, both small enough to read."""
    files = {"phenotype.hpoa": annotations.encode(), "hp.obo": (ontology or ONTOLOGY).encode()}
    mondo.import_release(root, "v2026-01-01", fetch=lambda url: mondo_files[url.rpartition("/")[2]].encode())
    return hpo.import_release(root, "v2026-01-01", fetch=lambda url: files[url.rpartition("/")[2]])


def recorded_release(library, *dataset_ids):
    """Skip a test of the stored library when the recorded files are not in the data cache; in CI that is a failure.

    The checks workflow fetches them before the suite runs, so a skip there would mean the stored records went
    unchecked while the run passed.
    """
    missing = [dataset_id for dataset_id in dataset_ids if not datasets.cache_path(library, records.read(library, "datasets", dataset_id)).exists()]
    if missing and os.environ.get("CI"):
        pytest.fail(f"{missing} are not in the data cache in CI: the stored conditions and rules would go unchecked")
    if missing:
        pytest.skip(f"NOT CHECKED: {missing} are not in the data cache here (uv run mech phenotypes --model copper --check fetches them)")


WILSON_CONDITION = {"id": "condition-wilson", "name": "Wilson disease", "mondo": {"id": "MONDO:0010200", "label": "Wilson disease"},
                    "xrefs": ["OMIM:277900"], "settable": True, "settings": WILSON, "run": {"duration_days": 3650.0, "interval_days": 10.0},
                    "chosen": "ATP7B at a twentieth, as the tests of the disease use."}
LIVER_RULE = {"id": "phenotype-liver-copper", "hp": {"id": "HP:0025321", "label": "Copper accumulation in liver"},
              "reading": {"name": "liver copper over healthy", "units": "ratio", "run": "condition", "observable": "Cu_hepatocyte",
                          "over": {"run": "condition", "arm": "healthy", "observable": "Cu_hepatocyte"}},
              "comparison": "ratio_to_healthy", "direction": "above", "threshold": 2, "basis": "Twice normal, for the test."}
URINE_RULE = {"id": "phenotype-urine-copper", "hp": {"id": "HP:0010839", "label": "Increased urinary copper concentration"},
              "reading": {"name": "urinary copper", "units": "microgram/day", "run": "condition", "observable": "J_urinary", "scale": 1000},
              "comparison": "absolute", "direction": "above", "threshold": 50, "basis": "The upper reference limit, for the test."}
LOW_COPPER = {"id": "phenotype-low-copper", "hp": {"id": "HP:0011967", "label": "Decreased circulating copper concentration"},
              "reading": {"name": "plasma copper", "units": "mg", "run": "condition", "observable": "Cu_plasma_total"},
              "comparison": "absolute", "direction": "below", "threshold": 0.001, "basis": "Far below anything the model gives, for the test."}
LIVER_LEFT = {"id": "phenotype-liver-left", "hp": {"id": "HP:0001392", "label": "Abnormality of the liver"},
              "no_rule": {"reason": "not_attempted", "why": "Liver injury is not built."}}


EXPECTED_LOW = {"id": "expectation-wilson-low-copper", "condition": "condition-wilson",
                "hp": {"id": "HP:0011967", "label": "Decreased circulating copper concentration"},
                "annotation_file": "Nothing for this term; Elevated circulating copper concentration from one patient."}


def basis(kind, record_id):
    return finding(key=record_id, target={"kind": kind, "id": record_id}, relation="basis")


def phenotype_file(root, **overrides):
    predicting(root)  # makes the model record
    return {"model": "copper", "conditions": [WILSON_CONDITION], "phenotypes": [LIVER_RULE, URINE_RULE, LOW_COPPER, LIVER_LEFT],
            "citations": [basis("conditions", "condition-wilson"), *(basis("phenotypes", rule["id"]) for rule in (LIVER_RULE, URINE_RULE, LOW_COPPER))],
            **overrides}


def test_the_annotation_file_and_the_ontology_are_read_from_a_recorded_release(root):
    (annotations, status), (ontology, _) = with_hpo(root, hpoa(("OMIM:277900", "HP:0001337"), ("OMIM:277900", "HP:0000007", {"aspect": "I"})))
    assert status == "new" and annotations["id"] == hpo.ANNOTATIONS and hpo.release(annotations) == "v2026-01-01" and ontology["file"] == "hp.obo"
    assert [row["hpo_id"] for row in hpo.annotations(root)] == ["HP:0001337", "HP:0000007"]
    terms = hpo.ontology(root)
    assert terms["HP:0025321"] == {"label": "Copper accumulation in liver", "parents": ["HP:0001392"], "obsolete": False}
    assert terms["HP:0000001"]["obsolete"] and "part_of" not in terms
    assert hpo.ancestors(terms, "HP:0011967") == {"HP:0011967", "HP:0010836", "HP:0001939", "HP:0000118"}
    assert hpo.systems(terms, "HP:0025321") == ["Abnormality of the digestive system"]
    assert with_hpo(root, hpoa(("OMIM:277900", "HP:0001337"), ("OMIM:277900", "HP:0000007", {"aspect": "I"})))[0][1] == "unchanged"
    with pytest.raises(ValueError, match="named as"):
        hpo.import_release(root, "latest")
    with pytest.raises(ValueError, match="not a phenotype.hpoa file"):
        hpo.parse_annotations("a\tb\n1\t2\n")
    with pytest.raises(ValueError, match="not an hp.obo file"):
        hpo.parse_ontology("format-version: 1.2\n\n[Term]\nid: HP:1\nname: x\n")


# Stanzas as they stand in the recorded hp.obo (release v2026-12-09): a parent with a trailing modifier, and a comment
# that ends in one. The first is why a parent has to be read as its id alone.
MODIFIED_STANZAS = """
[Term]
id: HP:0002955
name: Granulomatosis
is_a: HP:0000118 ! Phenotypic abnormality

[Term]
id: HP:5210337
name: Infectious granulomatosis
def: "Granulomatous inflammation with multiple granuloma formation attributable to a causative infectious agent, including bacteria, mycobacteria, fungi, or parasites." []
is_a: HP:0002955 {xref="PMID:11217431"} ! Granulomatosis
property_value: terms:contributor https://orcid.org/0000-0001-5535-2845
property_value: terms:contributor https://orcid.org/0009-0004-8124-8864

[Term]
id: HP:0020124
name: Echopraxia
comment: Involuntary imitation or repetition of another person's actions. {xref="PMID:22807284"}
is_a: HP:0000707 ! Abnormality of the nervous system
property_value: terms:creator https://orcid.org/0009-0005-6714-5727
"""


def test_a_parent_written_with_a_modifier_is_read_as_its_id():
    body, typedef = ONTOLOGY.split("\n[Typedef]")
    terms = hpo.parse_ontology(body + MODIFIED_STANZAS + "\n[Typedef]" + typedef)
    assert terms["HP:5210337"] == {"label": "Infectious granulomatosis", "parents": ["HP:0002955"], "obsolete": False}
    assert hpo.ancestors(terms, "HP:5210337") == {"HP:5210337", "HP:0002955", "HP:0000118"} and hpo.systems(terms, "HP:5210337") == ["Granulomatosis"]
    assert terms["HP:0020124"]["parents"] == ["HP:0000707"] and terms["HP:0020124"]["label"] == "Echopraxia"
    assert hpo.bare('HP:0030991 {xref="PMID:3972225"} ! Sclerosing cholangitis') == "HP:0030991"
    assert hpo.bare("true {by=\"someone\"}") == "true" and hpo.bare("Abnormality of metabolism/homeostasis") == "Abnormality of metabolism/homeostasis"
    # a parent that is not a term of the file, or not an id at all, stops the reading and is not left for a later lookup
    with pytest.raises(ValueError, match="parents that are not terms of the file"):
        hpo.parse_ontology(body + "\n[Term]\nid: HP:0009999\nname: Adrift\nis_a: HP:0008888 ! Nothing\n")
    with pytest.raises(ValueError, match="cannot be read"):
        hpo.parse_ontology(body + "\n[Term]\nid: HP:0009999\nname: Adrift\nis_a: somewhere above\n")
    with pytest.raises(ValueError, match="cannot be read"):
        hpo.parse_ontology(body + "\n[Term]\nid: HP:0009999\nname: Adrift\nis_obsolete: maybe\n")


def test_every_term_of_the_recorded_ontology_has_its_ancestors():
    """The recorded release itself: every parent is a term, so no term's ancestors can fail to be found."""
    library = REPO / "library"
    recorded_release(library, hpo.ONTOLOGY)
    terms = hpo.ontology(library)
    assert terms["HP:5210337"]["parents"] == ["HP:0002955"]
    assert all("HP:0000001" in hpo.ancestors(terms, term_id) for term_id, term in terms.items() if term["parents"])  # All, the top term


@pytest.mark.parametrize("cell, among", [("", None), ("HP:0040281", None), ("1/4", 4), ("0/2", 2), ("12%", None)])
def test_a_count_says_how_many_patients_were_examined(cell, among):
    assert hpo.examined(cell) == among


@pytest.mark.parametrize("cell, share", [("", None), ("HP:0040281", (0.8, 0.99)), ("HP:0040285", (0.0, 0.0)), ("1/4", (0.25, 0.25)), ("12%", (0.12, 0.12))])
def test_a_frequency_is_read_as_a_share_of_patients(cell, share):
    assert hpo.frequency(cell) == share


def test_a_frequency_that_is_none_of_the_three_forms_is_refused():
    with pytest.raises(ValueError, match="a frequency is"):
        hpo.frequency("often")


def test_annotation_rows_for_one_term_are_put_together():
    rows = hpo.parse_annotations(hpoa(
        ("OMIM:1", "HP:0001337"), ("ORPHA:2", "HP:0001337", {"frequency": "HP:0040283"}),          # one row unqualified: expected
        ("OMIM:1", "HP:0011967", {"frequency": "1/14"}), ("ORPHA:2", "HP:0011967", {"frequency": "HP:0040283", "onset": "HP:0003621"}),  # a minority
        ("OMIM:1", "HP:0032254", {"qualifier": "NOT"}), ("OMIM:1", "HP:0010839", {"frequency": "0/3"}),  # excluded; not seen in three
        ("OMIM:1", "HP:0001394", {"qualifier": "NOT"}), ("ORPHA:2", "HP:0001394"),                  # excluded by one source only
        ("OMIM:1", "HP:0025321", {"sex": "MALE"}), ("OMIM:1", "HP:0000007", {"aspect": "I"}), ("OMIM:9", "HP:0010836")))
    found = phenotypes.annotated(rows, ["OMIM:1", "ORPHA:2"])
    assert set(found) == {"HP:0001337", "HP:0011967", "HP:0032254", "HP:0010839", "HP:0001394", "HP:0025321"}
    assert found["HP:0001337"]["standing"] == "expected" and found["HP:0001337"]["sources"] == ["OMIM:1", "ORPHA:2"] and found["HP:0001337"]["basis"] == "file"
    assert found["HP:0011967"]["standing"] == "reported" and found["HP:0011967"]["onset"] == ["HP:0003621"]
    assert found["HP:0032254"]["standing"] == "excluded" and found["HP:0001394"]["standing"] == "expected"
    assert found["HP:0010839"]["standing"] == "not_seen" and found["HP:0010839"]["examined"] == 3  # not the same as annotated as excluded
    assert found["HP:0025321"]["sex"] == "MALE" and found["HP:0001337"]["sex"] is None


@pytest.mark.parametrize("cells, standing", [
    ([{"frequency": "1/1"}], "reported"), ([{"frequency": "2/2"}], "reported"), ([{"frequency": "4/4"}], "reported"),   # too few examined to give a rate
    # counts are pooled over papers before the rule is applied: three of three and four of four are seven of seven
    ([{"frequency": "3/3", "reference": "PMID:1"}, {"frequency": "4/4", "reference": "PMID:2"}], "expected"),
    ([{"frequency": "1/1", "reference": "PMID:1"}, {"frequency": "0/9", "reference": "PMID:2"}], "reported"),   # one of ten
    ([{"frequency": "2/4", "reference": "PMID:1"}, {"frequency": "0/4", "reference": "PMID:2"}], "reported"),   # two of eight: under 30%
    # one paper is counted once, though it is listed twice; of two counts from it the one among more patients is taken
    ([{"frequency": "3/3", "reference": "PMID:1"}, {"frequency": "3/3", "reference": "PMID:1"}], "reported"),
    ([{"frequency": "3/3", "reference": "PMID:1"}, {"frequency": "4/6", "reference": "PMID:1"}], "expected"),
    ([{"frequency": "5/5"}], "expected"), ([{"frequency": "4/5"}], "expected"), ([{"frequency": "1/5"}], "reported"),
    ([{"frequency": "1/1"}, {"frequency": "9/17"}], "expected"), ([{"frequency": "1/1"}, {"frequency": "HP:0040283"}], "reported"),
    ([{"frequency": "40%"}], "expected"), ([{"frequency": "10%"}], "reported"), ([{"frequency": "0%"}], "excluded"),
    ([{"frequency": "0/2"}], "not_seen"), ([{"frequency": "0/2"}, {"frequency": "0/40"}], "not_seen"), ([{"frequency": "HP:0040285"}], "excluded"),
    ([{"frequency": "0/2"}, {"qualifier": "NOT"}], "excluded"), ([{"frequency": "0/2"}, {"frequency": "1/1"}], "reported"),
])
def test_a_count_is_a_rate_only_when_enough_patients_were_examined(cells, standing):
    rows = hpo.parse_annotations(hpoa(*(("OMIM:1", "HP:0011967", cell) for cell in cells)))
    assert phenotypes.annotated(rows, ["OMIM:1"])["HP:0011967"]["standing"] == standing


def test_conditions_and_rules_are_recorded_with_what_they_rest_on(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    actions, rejected = phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    assert rejected == [] and [a["wrote"] for a in actions].count("condition") == 1 and [a["wrote"] for a in actions].count("phenotype") == 4
    condition, rule = records.read(root, "conditions", "condition-wilson"), records.read(root, "phenotypes", "phenotype-liver-copper")
    assert condition["model"] == "copper" and condition["settings"] == WILSON and condition["version"] == 1
    assert rule["threshold"] == 2 and "value" not in rule["reading"] and "model" not in rule  # nothing worked out is stored
    assert phenotypes.sourced(root, "conditions", "condition-wilson") and phenotypes.sourced(root, "phenotypes", "phenotype-liver-copper")
    assert phenotypes.faults(root) == []
    assert phenotypes.record(root, phenotype_file(root), "hand", read_paper) == ([], [])  # the same file again writes nothing
    again, _ = phenotypes.record(root, phenotype_file(root, phenotypes=[{**LIVER_RULE, "threshold": 3}], conditions=[], citations=[]), "hand", read_paper)
    assert again == [{"wrote": "phenotype", "ref": "phenotype-liver-copper@v2"}]


def test_a_citation_that_is_turned_away_leaves_nothing_behind(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    good = phenotype_file(root)
    wrong = {**basis("phenotypes", "phenotype-low-copper"), "quote": "40% of an oral copper dose was absorbed"}  # not what the paper says
    before = sorted(path.relative_to(root) for path in root.rglob("*.yaml"))
    actions, rejected = phenotypes.record(root, {**good, "citations": [*good["citations"][:3], wrong]}, "hand", read_paper)
    assert actions == [] and len(rejected) == 1 and "not word for word" in rejected[0]["why"]
    # neither the three rules with good citations, nor the condition, nor any citation or passage was written
    assert sorted(path.relative_to(root) for path in root.rglob("*.yaml")) == before
    for kind in ("conditions", "phenotypes", "expectations", "citations", "passages"):
        assert records.latest(root, kind) == []
    # a paper that cannot be read, and a citation that reports a difference, are turned away the same way
    _, unread = phenotypes.record(root, {**good, "citations": [*good["citations"][:3], {**wrong, "pmid": "999"}]}, "hand", read_paper)
    _, differs = phenotypes.record(root, {**good, "citations": [*good["citations"], {**basis("phenotypes", "phenotype-low-copper"), "relation": "differs"}]}, "hand", read_paper)
    assert "PMID:999 has no abstract" in unread[0]["why"] and "goes in a findings file" in differs[0]["why"]
    assert records.latest(root, "conditions") == [] and records.latest(root, "citations") == []
    # the file as it should be then goes in whole
    actions, rejected = phenotypes.record(root, good, "hand", read_paper)
    assert rejected == [] and [a["wrote"] for a in actions].count("citation") == 4


def test_an_expectation_is_recorded_with_its_source_and_used_in_the_comparison(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0032254", {"frequency": "1/1"})))
    given = phenotype_file(root, expectations=[EXPECTED_LOW])
    given["citations"].append(basis("expectations", "expectation-wilson-low-copper"))
    actions, rejected = phenotypes.record(root, given, "hand", read_paper)
    assert rejected == [] and {"wrote": "expectation", "ref": "expectation-wilson-low-copper@v1"} in actions
    stored = records.read(root, "expectations", "expectation-wilson-low-copper")
    assert stored["condition"] == "condition-wilson" and phenotypes.sourced(root, "expectations", stored["id"]) and phenotypes.faults(root) == []
    assert [e["id"] for e in phenotypes.expectations_of(root, "condition-wilson")] == [stored["id"]] and phenotypes.expectations_of(root, "condition-other") == []
    (wilson,) = phenotypes.comparison(root, "copper")
    # the model does not show low copper here (the test rule's threshold is far below it): a miss, though the file has only the opposite term
    assert [e["hp"]["id"] for e in wilson["groups"]["missed"]] == ["HP:0011967"] and wilson["groups"]["missed"][0]["against"]["basis"] == "literature"
    assert wilson["annotated_terms"] == 1 and wilson["literature_terms"] == 1 and wilson["expected_terms"] == 2 and phenotypes.adds_up(wilson) == []
    text = "\n".join(phenotypes.as_text([wilson]))
    assert "Not shown, though expected: a miss: 1" in text and "from the literature (expectation-wilson-low-copper@v1); the file has: Nothing for this term" in text
    # an expectation nothing cited stands behind is a fault and is not used; so is a second one for the same term, or one for no condition
    records.append(root, "expectations", {**EXPECTED_LOW, "id": "expectation-second", "written_by": "hand", "created": "2026-12-31"})
    records.append(root, "expectations", {**EXPECTED_LOW, "id": "expectation-adrift", "condition": "condition-none", "hp": {"id": "HP:0025321", "label": "Liver copper"}, "written_by": "hand", "created": "2026-12-31"})
    faults = phenotypes.faults(root)
    assert any("expectation-second@v1: no citation says the finding is established" in f for f in faults) and any("more than one expectation for HP:0011967" in f for f in faults)
    assert any("expectation-adrift@v1: no condition 'condition-none'" in f for f in faults) and any("expectation-adrift@v1: HP:0025321 is not 'Liver copper'" in f for f in faults)
    assert [e["id"] for e in phenotypes.expectations_of(root, "condition-wilson")] == [stored["id"]]


def test_a_rule_is_held_to_what_the_components_write(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    assert phenotypes.faults(root) == []  # the urine rule is scaled, so its units are not compared; the others match or are ratios
    written_in = next(output["units"] for component in records.latest(root, "components") for output in component["outputs"] if output["name"] == "Cu_plasma_total")
    records.append(root, "phenotypes", {**LOW_COPPER, "reading": {**LOW_COPPER["reading"], "units": "microgram/dL"}, "written_by": "hand", "created": "2026-12-31"})
    records.append(root, "phenotypes", {**URINE_RULE, "id": "phenotype-nowhere", "hp": {"id": "HP:0032254", "label": "Elevated circulating copper concentration"},
                                        "reading": {**URINE_RULE["reading"], "observable": "Cu_nowhere"}, "written_by": "hand", "created": "2026-12-31"})
    records.append(root, "phenotypes", {"id": "phenotype-waiting", "hp": {"id": "HP:0001337", "label": "Tremor"},
                                        "no_rule": {"reason": "needs_threshold", "why": "None found.", "observable": "tremor_amplitude"}, "written_by": "hand", "created": "2026-12-31"})
    faults = phenotypes.faults(root)
    assert any(f"phenotype-low-copper@v2: reads Cu_plasma_total in microgram/dL, and it is written in ['{written_in}']" in f for f in faults)
    assert any("phenotype-nowhere@v1: no component writes 'Cu_nowhere'" in f for f in faults) and any("phenotype-waiting@v1: no component writes 'tremor_amplitude'" in f for f in faults)


AE = {"id": "condition-ae", "name": "Acrodermatitis enteropathica", "mondo": {"id": "MONDO:0008713", "label": "acrodermatitis enteropathica"},
      "settable": False, "settings": [], "chosen": "Loss of SLC39A4.",
      "needs": [{"what": "SLC39A4 function as a setting", "target": {"kind": "components", "id": INTESTINE}}]}


@pytest.mark.parametrize("change, message", [
    ({"conditions": [{**WILSON_CONDITION, "mondo": {"id": "OMIM:277900", "label": "Wilson disease"}}]}, "a term is"),
    ({"conditions": [{**WILSON_CONDITION, "mondo": None}]}, "says so in its note"),
    ({"conditions": [{**WILSON_CONDITION, "xrefs": ["MONDO:0010200"]}]}, "an xref names"),
    ({"conditions": [{**WILSON_CONDITION, "settings": []}]}, "has settings and a run"),
    ({"conditions": [{**WILSON_CONDITION, "settings": [{"component": HEPATIC, "parameter": "no_such", "factor": 0.1}]}]}, "no parameter 'no_such'"),
    ({"conditions": [{**WILSON_CONDITION, "settings": [{"component": HEPATIC, "parameter": "ATP7B_activity"}]}]}, "a value or a factor"),
    ({"conditions": [{**WILSON_CONDITION, "run": {"duration_days": 10.0}}]}, "a run is"),
    ({"conditions": [{**WILSON_CONDITION, "run": {"duration_days": 10.0, "interval_days": 1.0, "perturbation": []}}]}, "a condition's run is"),
    ({"conditions": [{**WILSON_CONDITION, "result": "hit"}]}, "unknown \\['result'\\]"),
    ({"conditions": [{**AE, "needs": []}]}, "says what it needs"),
    ({"conditions": [{**AE, "settings": WILSON}]}, "has no settings"),
    ({"conditions": [{**AE, "needs": [{"what": "x", "target": {"kind": "components", "id": "no-such"}}]}]}, "no-such"),
    ({"phenotypes": [{**LIVER_RULE, "hp": {"id": "HP:0025321", "label": "Liver copper"}}]}, "'Copper accumulation in liver' in the recorded ontology"),
    ({"phenotypes": [{**LIVER_RULE, "hp": {"id": "HP:0000001", "label": "Gone"}}]}, "obsolete"),
    ({"phenotypes": [{**LIVER_RULE, "hp": {"id": "HP:9999999", "label": "Nothing"}}]}, "not a term of"),
    ({"phenotypes": [{**LIVER_RULE, "comparison": "absolute"}]}, "does not read the healthy arm"),
    ({"phenotypes": [{**URINE_RULE, "comparison": "ratio_to_healthy"}]}, "over the same observable in the healthy arm"),
    ({"phenotypes": [{**URINE_RULE, "direction": "high"}]}, "direction one of"),
    ({"phenotypes": [{**URINE_RULE, "threshold": "50"}]}, "a number as its threshold"),
    ({"phenotypes": [{**URINE_RULE, "basis": " "}]}, "what the threshold rests on"),
    ({"phenotypes": [{**URINE_RULE, "reading": {**URINE_RULE["reading"], "run": "wilson"}}]}, "names a run"),
    ({"phenotypes": [{**URINE_RULE, "reading": {**URINE_RULE["reading"], "value": 3.0}}]}, "stores no value"),
    ({"phenotypes": [{**URINE_RULE, "no_rule": {"reason": "not_attempted", "why": "x"}}]}, "in place of a rule"),
    ({"phenotypes": [{**LIVER_LEFT, "no_rule": {"reason": "too hard", "why": "x"}}]}, "reason one of"),
    ({"phenotypes": [{"id": "phenotype-x", "hp": LIVER_RULE["hp"]}]}, "a rule is missing"),
    ({"citations": []}, "no citation of relation 'basis'"),
    ({"results": []}, "unknown \\['results'\\]"),
    ({"conditions": [{**WILSON_CONDITION, "patients": "the old"}]}, "patients is one of"),
    ({"phenotypes": [{**URINE_RULE, "population": "everyone"}]}, "population is one of"),
    ({"phenotypes": [{**LIVER_LEFT, "population": "adults"}]}, "in place of a rule"),
    ({"expectations": [{**EXPECTED_LOW, "annotation_file": " "}]}, "what the annotation file has"),
    ({"expectations": [{**EXPECTED_LOW, "hp": {"id": "HP:0011967", "label": "Low copper"}}]}, "in the recorded ontology"),
    ({"expectations": [{**EXPECTED_LOW, "condition": "condition-none"}]}, "condition-none"),
    ({"expectations": [{**EXPECTED_LOW, "strength": "high"}]}, "unknown \\['strength'\\]"),
    ({"expectations": [EXPECTED_LOW]}, "expectations/expectation-wilson-low-copper has no citation of relation 'basis'"),
])
def test_a_condition_or_rule_that_is_not_well_formed_is_not_written(root, change, message):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    with pytest.raises((ValueError, KeyError), match=message):
        phenotypes.record(root, phenotype_file(root, **change), "hand", read_paper)
    assert not records.latest(root, "conditions") and not records.latest(root, "phenotypes") and not records.latest(root, "expectations")


def test_a_condition_that_cannot_be_set_yet_is_recorded_with_what_it_needs(root):
    with_hpo(root, hpoa(("OMIM:201100", "HP:0001337")))
    actions, _ = phenotypes.record(root, phenotype_file(root, conditions=[{**AE, "xrefs": ["OMIM:201100"]}], phenotypes=[], citations=[basis("conditions", "condition-ae")]), "hand", read_paper)
    assert actions[0] == {"wrote": "condition", "ref": "condition-ae@v1"}
    with pytest.raises(ValueError, match="cannot be set yet"):
        phenotypes.evaluate(root, records.read(root, "conditions", "condition-ae"), [])
    (found,) = phenotypes.comparison(root, "copper")
    assert found["settable"] is False and found["annotated_terms"] == 1 and found["needs"][0]["what"] == "SLC39A4 function as a setting" and "groups" not in found
    text = phenotypes.as_text([found])
    assert any("1 terms in the annotation file" in line for line in text) and any("cannot be set yet" in line for line in text)
    assert any("| Acrodermatitis enteropathica | not settable |" in line for line in phenotypes.as_markdown([found])) and phenotypes.adds_up(found) == []


def test_each_rule_is_read_under_a_condition_and_absolute_rules_in_health_too(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    result = composite.run(root, [records.read(root, "components", c) for c in (INTESTINE, HEPATIC)], perturbation=WILSON, duration=3650.0, interval=10.0)
    found = {entry["hp"]["id"]: entry for entry in phenotypes.evaluate(root, records.read(root, "conditions", "condition-wilson"), records.latest(root, "phenotypes"))}
    assert set(found) == {"HP:0025321", "HP:0010839", "HP:0011967"}  # a record that says why there is no rule is not read
    liver, urine, low = found["HP:0025321"], found["HP:0010839"], found["HP:0011967"]
    assert liver["value"] == pytest.approx(result["perturbed"]["Cu_hepatocyte"] / result["healthy"]["Cu_hepatocyte"]) and liver["shown"] and "healthy" not in liver
    assert urine["value"] == pytest.approx(1000 * result["perturbed"]["J_urinary"]) and urine["healthy"] == pytest.approx(1000 * result["healthy"]["J_urinary"])
    assert urine["shown"] == (urine["value"] > 50) and urine["shown_in_health"] is False
    assert low["shown"] is False and low["status"] == "read"
    # each reading is also taken four fifths of the way through the run, to see whether the run brought it to rest
    earlier = composite.run(root, [records.read(root, "components", c) for c in (INTESTINE, HEPATIC)], perturbation=WILSON, duration=2920.0, interval=10.0)
    assert liver["earlier_days"] == 2920.0 and liver["earlier"] == pytest.approx(earlier["perturbed"]["Cu_hepatocyte"] / earlier["healthy"]["Cu_hepatocyte"])
    assert liver["moving"] == model_readings.has_moved(liver["earlier"], liver["value"]) and "limit" not in urine
    # a condition whose patients are infants says so of every absolute rule whose range is not an infant's
    infant = {**records.read(root, "conditions", "condition-wilson"), "patients": "infants"}
    limited = {entry["hp"]["id"]: entry.get("limit") for entry in phenotypes.evaluate(root, infant, [{**URINE_RULE, "population": "adults", "version": 1}, {**LOW_COPPER, "population": "infants", "version": 1}, {**LIVER_RULE, "version": 1}])}
    assert limited == {"HP:0010839": {"range_of": "adults", "patients": "infants"}, "HP:0011967": None, "HP:0025321": None}


def test_a_rule_without_a_source_or_without_its_observable_is_not_worked_out(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    unsourced = records.append(root, "phenotypes", {**{k: v for k, v in LOW_COPPER.items()}, "id": "phenotype-unsourced", "hp": {"id": "HP:0032254", "label": "Elevated circulating copper concentration"},
                                                    "written_by": "hand", "created": "2026-12-29"})
    zinc = records.append(root, "phenotypes", {**URINE_RULE, "id": "phenotype-zinc", "reading": {**URINE_RULE["reading"], "observable": "Zn_serum"}, "written_by": "hand", "created": "2026-12-29"})
    literature.cite(root, basis("phenotypes", "phenotype-zinc"), None, "hand", read_paper)
    found = {entry["rule"]: entry for entry in phenotypes.evaluate(root, records.read(root, "conditions", "condition-wilson"), records.latest(root, "phenotypes"))}
    assert found[records.ref(unsourced)]["status"] == "unsourced" and "value" not in found[records.ref(unsourced)]
    assert found[records.ref(zinc)]["status"] == "not_readable" and found[records.ref(zinc)]["lacks"] == ["Zn_serum"]
    assert any("phenotype-unsourced@v1: no citation" in fault for fault in phenotypes.faults(root))
    assert any("HP:0010839 has more than one rule" in fault for fault in phenotypes.faults(root))


def read_entry(rule, value, shown):
    return {"rule": f"{rule['id']}@v1", "hp": rule["hp"], "units": rule["reading"]["units"], "threshold": rule["threshold"], "direction": rule["direction"],
            "comparison": rule["comparison"], "status": "read", "value": value, "shown": shown}


def groups_of(evaluated, rules, rows, xrefs=("OMIM:1",), expectations=()):
    terms = hpo.parse_ontology(ONTOLOGY)
    stored, expectations = [{**rule, "version": 1} for rule in rules], [{**expectation, "version": 1} for expectation in expectations]
    annotations = phenotypes.annotated(hpo.parse_annotations(hpoa(*rows)), list(xrefs)) if xrefs else None
    found = phenotypes.compare(evaluated, stored, annotations, terms, expectations)
    entry = {"condition": "condition-x@v1", "settable": True, "groups": found, "rules": len(evaluated),
             "expected_terms": len(phenotypes.expected(annotations, expectations))}
    assert phenotypes.adds_up(entry) == []  # every rule in one group, every expected term under a rule or in one term group
    return {name: [entry["hp"]["id"] for entry in entries] for name, entries in found.items() if entries}


def test_what_a_condition_shows_is_set_against_what_the_disease_is_annotated_with():
    shown = [read_entry(LIVER_RULE, 12.0, True), read_entry(URINE_RULE, 300.0, True), read_entry(LOW_COPPER, 0.5, False)]
    # annotated: liver copper (shown), low copper (not shown: a miss), tremor (nothing reads it), cirrhosis (left alone).
    # Urinary copper is shown and the file does not have it: that is not called a false alarm.
    assert groups_of(shown, [LIVER_RULE, URINE_RULE, LOW_COPPER, LIVER_LEFT],
                     [("OMIM:1", "HP:0025321"), ("OMIM:1", "HP:0011967"), ("OMIM:1", "HP:0001337"), ("OMIM:1", "HP:0001394")]) == {
        "shown_expected": ["HP:0025321"], "missed": ["HP:0011967"], "shown_not_annotated": ["HP:0010839"], "nothing_to_read": ["HP:0001337"], "not_attempted": ["HP:0001394"]}


def test_a_more_specific_term_shows_a_general_one_and_a_general_annotation_is_no_miss():
    low = read_entry(LOW_COPPER, 0.0001, True)
    # the disease is annotated with abnormal copper; the model shows low copper, which is a kind of it
    assert groups_of([low], [LOW_COPPER], [("OMIM:1", "HP:0010836")]) == {"shown_expected": ["HP:0011967"]}
    quiet = read_entry(LOW_COPPER, 0.5, False)
    # not shown, and only the general term is expected: no miss, since another kind of it could answer. The rule is
    # still listed, with its value, and the general term is named under it and not as something nothing reads.
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0010836")]) == {"not_shown_under_broader": ["HP:0011967"]}
    terms = hpo.parse_ontology(ONTOLOGY)
    found = phenotypes.compare([quiet], [], phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0010836"))), ["OMIM:1"]), terms)
    assert found["not_shown_under_broader"][0]["against"]["hp"]["id"] == "HP:0010836" and phenotypes.answered(found) == ["HP:0010836"]
    # a rule shown beside an annotated sibling is not on its line
    assert groups_of([low], [LOW_COPPER], [("OMIM:1", "HP:0032254")]) == {"shown_not_annotated": ["HP:0011967"], "nothing_to_read": ["HP:0032254"]}
    # a rule for a general term: shown when only the specific term is expected, it is listed as that; not shown, it is a miss
    general = {"id": "phenotype-any-copper", "hp": {"id": "HP:0010836", "label": "Abnormal circulating copper concentration"}, **{k: LOW_COPPER[k] for k in ("reading", "comparison", "direction", "threshold", "basis")}}
    assert groups_of([read_entry(general, 0.0001, True)], [general], [("OMIM:1", "HP:0011967")]) == {"shown_broader": ["HP:0010836"]}
    assert groups_of([read_entry(general, 0.5, False)], [general], [("OMIM:1", "HP:0011967")]) == {"missed": ["HP:0010836"]}


def test_qualified_annotations_are_not_plain_expected_terms():
    quiet, loud = read_entry(LOW_COPPER, 0.5, False), read_entry(LOW_COPPER, 0.0001, True)
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "HP:0040283"})]) == {"not_shown_reported": ["HP:0011967"]}
    # shown, and the term is only reported: its own group, not counted with what is shown as expected
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "HP:0040283"})]) == {"shown_reported": ["HP:0011967"]}
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "HP:0040282"})]) == {"missed": ["HP:0011967"]}
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"qualifier": "NOT"})]) == {"not_shown_as_excluded": ["HP:0011967"]}
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"qualifier": "NOT"})]) == {"shown_though_excluded": ["HP:0011967"]}
    # none of two patients is an observation of two patients, not the disease annotated as lacking the term
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0010836", {"frequency": "0/2"})]) == {"shown_though_not_seen": ["HP:0011967"]}
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0010836", {"frequency": "0/2"})]) == {"not_shown_not_seen": ["HP:0011967"]}
    # one patient of one says the term was seen, not how often: not showing it is no miss
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "1/1"})]) == {"not_shown_reported": ["HP:0011967"]}
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "4/5"})]) == {"missed": ["HP:0011967"]}
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0001337", {"qualifier": "NOT"})]) == {"shown_not_annotated": ["HP:0011967"], "excluded_no_rule": ["HP:0001337"]}
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"sex": "FEMALE"})]) == {"sex_limited": ["HP:0011967"]}
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"onset": "HP:0003621"})]) == {"missed": ["HP:0011967"]}  # onset is carried, not used
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0001337")]) == {"nothing_to_read": ["HP:0001337"], "not_shown_not_annotated": ["HP:0011967"]}
    # the nearest annotated term decides: low copper is shown, abnormal copper was not seen in two, and a term far above is expected
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0010836", {"frequency": "0/2"}), ("OMIM:1", "HP:0001939")]) == {"shown_though_not_seen": ["HP:0011967"]}


def test_counts_are_pooled_over_papers_and_a_standing_near_the_line_says_so():
    def standing(*cells):
        return phenotypes.annotated(hpo.parse_annotations(hpoa(*(("OMIM:1" if i % 2 == 0 else "ORPHA:2", "HP:0011967", cell) for i, cell in enumerate(cells)))), ["OMIM:1", "ORPHA:2"])["HP:0011967"]
    two_papers = standing({"frequency": "3/3", "reference": "PMID:1"}, {"frequency": "4/4", "reference": "PMID:2"})
    assert two_papers["standing"] == "expected" and two_papers["pooled"] == {"seen": 7, "examined": 7, "papers": 2} and two_papers["by_count"] and two_papers["near_line"]
    # the same paper under the OMIM id and the Orphanet id is one paper
    same = standing({"frequency": "4/4", "reference": "PMID:1"}, {"frequency": "4/4", "reference": "PMID:1"})
    assert same["standing"] == "reported" and same["pooled"] == {"seen": 4, "examined": 4, "papers": 1} and same["near_line"]  # one patient short of the line
    # rows with no reference cannot be told apart and each stands alone
    assert standing({"frequency": "3/3"}, {"frequency": "3/3"})["pooled"] == {"seen": 6, "examined": 6, "papers": 2}
    # far from the line, or decided by a row that is not a count, the convention is not what the standing rests on
    assert standing({"frequency": "12/12", "reference": "PMID:1"})["near_line"] is False and standing({"frequency": "1/1", "reference": "PMID:1"})["near_line"] is False
    also_a_term = standing({"frequency": "5/5", "reference": "PMID:1"}, {"frequency": "HP:0040282"})
    assert also_a_term["standing"] == "expected" and also_a_term["by_count"] is False and also_a_term["near_line"] is False
    assert standing({"frequency": "5/5", "reference": "PMID:1"}, {"frequency": "HP:0040283"})["by_count"] is True  # the term row alone would say reported
    none = standing({"frequency": "0/2", "reference": "PMID:1"}, {"frequency": "0/3", "reference": "PMID:2"})
    assert none["standing"] == "not_seen" and none["examined"] == 5 and none["near_line"] is False
    # a miss that rests on such a count is marked where it is printed, and named under the summary table; an expectation takes the mark off
    quiet, terms = read_entry(LOW_COPPER, 0.5, False), hpo.parse_ontology(ONTOLOGY)
    annotations = phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967", {"frequency": "5/5", "reference": "PMID:1"}))), ["OMIM:1"])
    entry = {"condition": "condition-x@v1", "name": "A disease", "mondo": None, "xrefs": ["OMIM:1"], "sourced": True, "patients": "adults", "settable": True,
             "annotated_terms": 1, "literature_terms": 0, "expected_terms": 1, "differences": [], "rules": 1, "groups": phenotypes.compare([quiet], [], annotations, terms)}
    assert entry["groups"]["missed"][0]["against"]["near_line"] is True
    text, table = "\n".join(phenotypes.as_text([entry])), "\n".join(phenotypes.as_markdown([entry]))
    assert "5 of 5 patients in 1 paper: near the line of 5 examined, so this standing rests on that convention" in text
    assert "Misses that rest on a count near the line of 5 patients examined, and on nothing else: A disease: Decreased circulating copper concentration (5 of 5)." in table
    sourced = {**entry, "groups": phenotypes.compare([quiet], [], annotations, terms, [{**EXPECTED_LOW, "version": 1}])}
    assert sourced["groups"]["missed"][0]["against"].get("near_line") is None and "Misses that rest on" not in "\n".join(phenotypes.as_markdown([sourced]))


def test_a_condition_s_mondo_term_is_held_to_its_label_and_its_disease_ids(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321"), ("ORPHA:905", "HP:0025321")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    assert phenotypes.faults(root) == [] and mondo.matches(root)["MONDO:0010200"] == {"label": "Wilson disease", "xrefs": {"OMIM:277900"}}
    assert mondo.matches(root)["MONDO:0000001"]["xrefs"] == {"ORPHA:377788"}  # written as the annotation file writes Orphanet ids
    def faults_of(**changes):
        records.append(root, "conditions", {**WILSON_CONDITION, "model": "copper", "written_by": "hand", "created": "2026-12-31", **changes})
        return [fault for fault in phenotypes.faults(root) if "MONDO" in fault]
    assert "is 'Wilson disease' in the recorded MONDO release, not 'Wilsons disease'" in faults_of(mondo={"id": "MONDO:0010200", "label": "Wilsons disease"})[0]
    assert "matches ['OMIM:277900'] in the recorded MONDO release, and the record gives ['OMIM:277900', 'ORPHA:905']" in faults_of(xrefs=["OMIM:277900", "ORPHA:905"])[0]
    assert "matches ['OMIM:277900'] in the recorded MONDO release, and the record gives []" in faults_of(xrefs=[])[0]
    assert "MONDO:0011426 has no exact OMIM or Orphanet match in the recorded MONDO release" in faults_of(mondo={"id": "MONDO:0011426", "label": "aceruloplasminemia"})[0]
    assert faults_of(mondo={"id": "MONDO:0011426", "label": "aceruloplasminemia"}, xrefs=[]) == []  # nothing in the files to hold it to
    assert faults_of(mondo=None, note="No MONDO term.", xrefs=[]) == []
    with pytest.raises(ValueError, match="named as"):
        mondo.import_release(root, "latest")
    with pytest.raises(ValueError, match="not a MONDO mapping file"):
        mondo.parse("a\tb\n1\t2\n")
    with pytest.raises(ValueError, match="not an exact match"):
        mondo.parse(MONDO_HEADER + "MONDO:0010200\tWilson disease\tskos:closeMatch\tOMIM:277900\tx\ty\n")


def test_conditions_go_unchecked_out_loud_when_the_mondo_files_are_not_recorded(root):
    files = {"phenotype.hpoa": hpoa(("OMIM:277900", "HP:0025321")).encode(), "hp.obo": ONTOLOGY.encode()}
    hpo.import_release(root, "v2026-01-01", fetch=lambda url: files[url.rpartition("/")[2]])
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    assert phenotypes.faults(root) == ["the MONDO mapping files are not recorded, so no condition's MONDO term is checked against its label and xrefs: "
                                       "uv run mech import-mondo --release v2026-01-01".replace("v2026-01-01", "v2026-12-01")]


def test_a_term_shown_and_only_reported_is_not_called_shown_as_expected():
    loud, quiet = read_entry(LOW_COPPER, 0.0001, True), read_entry(LOW_COPPER, 0.5, False)
    terms = hpo.parse_ontology(ONTOLOGY)
    # a count among fewer than five patients says the term was seen, not that the disease is expected to have it;
    # the group and the note in brackets say the same thing
    for frequency in ("1/1", "4/4", "1/20"):
        assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": frequency})]) == {"shown_reported": ["HP:0011967"]}
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "4/5"})]) == {"shown_expected": ["HP:0011967"]}
    # pooled over two papers the same counts are a rate, and the term is expected
    pooled = [("OMIM:1", "HP:0011967", {"frequency": "3/3", "reference": "PMID:1"}), ("OMIM:1", "HP:0011967", {"frequency": "4/4", "reference": "PMID:2"})]
    assert groups_of([loud], [LOW_COPPER], pooled) == {"shown_expected": ["HP:0011967"]}
    # the more specific rule under a general term that is only reported
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0010836", {"frequency": "2/2"})]) == {"shown_reported": ["HP:0011967"]}
    # an expectation from the literature puts the term on a source, and then it is shown as expected
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "4/4"})], expectations=[EXPECTED_LOW]) == {"shown_expected": ["HP:0011967"]}
    # limited to one sex it is not compared, as for the other groups
    assert groups_of([loud], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "1/1", "sex": "FEMALE"})]) == {"sex_limited": ["HP:0011967"]}
    found = phenotypes.compare([loud, read_entry(LIVER_RULE, 12.0, True), read_entry(URINE_RULE, 10.0, False)], [],
                               phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967", {"frequency": "4/4"}), ("OMIM:1", "HP:0025321"))), ["OMIM:1"]), terms)
    entry = {"condition": "condition-x@v1", "name": "X", "mondo": None, "xrefs": ["OMIM:1"], "sourced": True, "patients": "adults", "settable": True, "groups": found,
             "rules": 3, "expected_terms": 2, "annotated_terms": 2, "literature_terms": 0, "differences": []}
    assert phenotypes.adds_up(entry) == []
    assert {name: [e["hp"]["id"] for e in found[name]] for name in phenotypes.RULE_GROUPS if found[name]} == {
        "shown_expected": ["HP:0025321"], "shown_reported": ["HP:0011967"], "not_shown_not_annotated": ["HP:0010839"]}
    assert found["shown_reported"][0]["against"]["standing"] == "reported" and found["shown_reported"][0]["against"]["near_line"] is True
    # the same standing is named the same way whether the model shows the term or not
    assert phenotypes.TITLES["shown_reported"].split("; ")[1] == phenotypes.TITLES["not_shown_reported"].split("; ")[1]
    text = "\n".join(phenotypes.as_text([entry]))
    assert "Shown, as expected: 1\n" in text and "Shown; reported in a minority or in too few patients for a rate: 1\n" in text
    assert text.index("Shown; reported") < text.index("[reported; 4 of 4 patients in 1 paper: near the line of 5 examined") < text.index("Not shown and not annotated")
    # the counts: a column of its own, and the row still adds up to the rules
    counted = phenotypes.summary([entry])
    assert counted["rule_columns"] == ["shown_expected", "shown_reported", "missed", "shown_not_annotated", "not_shown_not_annotated"]
    assert counted["rules"][0]["counts"] == {"shown_expected": 1, "shown_reported": 1, "missed": 0, "shown_not_annotated": 0, "not_shown_not_annotated": 1}
    assert sum(counted["rules"][0]["counts"].values()) == counted["rules"][0]["rules"] == 3
    table = phenotypes.as_markdown([entry])
    assert table[2] == "| Condition | Rules | Shown, expected | Shown, only reported | Missed | Shown, not annotated | Not shown, not annotated |" and table[4] == "| X | 3 | 1 | 1 | 0 | 0 | 1 |"
    assert "- Shown; reported in a minority or in too few patients for a rate (1):" in table
    # two groups say where the annotated term sits and not how strongly it is annotated: a narrower or a broader term
    # that is only reported is in the same group as an expected one, the title says so, and the row carries the standing
    general = {"id": "phenotype-any-copper", "hp": {"id": "HP:0010836", "label": "Abnormal circulating copper concentration"}, **{k: LOW_COPPER[k] for k in ("reading", "comparison", "direction", "threshold", "basis")}}
    for frequency, standing in (("1/1", "reported"), ("4/5", "expected")):
        narrower = phenotypes.compare([read_entry(general, 0.0001, True)], [], phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967", {"frequency": frequency}))), ["OMIM:1"]), terms)
        assert [e["against"]["standing"] for e in narrower["shown_broader"]] == [standing] and not narrower["shown_expected"] and not narrower["shown_reported"]
        broader = phenotypes.compare([quiet], [], phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0010836", {"frequency": frequency}))), ["OMIM:1"]), terms)
        assert [e["against"]["standing"] for e in broader["not_shown_under_broader"]] == [standing] and not broader["missed"] and not broader["not_shown_reported"]
    only_reported = phenotypes.compare([read_entry(general, 0.0001, True)], [], phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967", {"frequency": "1/1"}))), ["OMIM:1"]), terms)
    assert "[reported; 1 of 1 patients in 1 paper; frequency 1/1]" in phenotypes._said(only_reported["shown_broader"][0])
    for name in ("shown_broader", "not_shown_under_broader"):
        assert phenotypes.TITLES[name].endswith("is expected or reported") and "expected" not in phenotypes.SHORT[name]
    # nothing the model does not show is moved by the new group
    assert groups_of([quiet], [LOW_COPPER], [("OMIM:1", "HP:0011967", {"frequency": "4/4"})]) == {"not_shown_reported": ["HP:0011967"]}


def test_a_finding_established_in_the_literature_is_expected_whatever_the_file_has():
    low, quiet, high = read_entry(LOW_COPPER, 0.0001, True), read_entry(LOW_COPPER, 0.5, False), read_entry({**LOW_COPPER, "id": "phenotype-high-copper", "hp": {"id": "HP:0032254", "label": "Elevated circulating copper concentration"}}, 0.5, False)
    only_the_opposite = [("OMIM:1", "HP:0032254", {"frequency": "1/1"})]
    # without the expectation the shown term is only "not annotated"; with it, it is shown and expected
    assert groups_of([low, high], [LOW_COPPER], only_the_opposite) == {"shown_not_annotated": ["HP:0011967"], "not_shown_reported": ["HP:0032254"]}
    assert groups_of([low, high], [LOW_COPPER], only_the_opposite, expectations=[EXPECTED_LOW]) == {"shown_expected": ["HP:0011967"], "not_shown_reported": ["HP:0032254"]}
    # and a model that does not show it has missed it, though the file never listed the term
    assert groups_of([quiet], [LOW_COPPER], only_the_opposite[:0] + [("OMIM:1", "HP:0001337")], expectations=[EXPECTED_LOW]) == {"missed": ["HP:0011967"], "nothing_to_read": ["HP:0001337"]}
    # a condition with no disease id in the file is compared with the expectations alone
    assert groups_of([quiet], [LOW_COPPER], [], xrefs=(), expectations=[EXPECTED_LOW]) == {"missed": ["HP:0011967"]}
    # the entry says where the expectation comes from and what the file has; where the file agrees, both are named
    terms = hpo.parse_ontology(ONTOLOGY)
    stored = {**EXPECTED_LOW, "version": 1}
    against = phenotypes.compare([low], [], phenotypes.annotated(hpo.parse_annotations(hpoa(*only_the_opposite)), ["OMIM:1"]), terms, [stored])["shown_expected"][0]["against"]
    assert against["basis"] == "literature" and against["expectation"] == "expectation-wilson-low-copper@v1" and against["file_has"].startswith("Nothing for this term") and "file" not in against
    both = phenotypes.expected(phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967"))), ["OMIM:1"]), [stored])["HP:0011967"]
    assert both["basis"] == "file and literature" and both["file"] == "expected"
    denied = phenotypes.expected(phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967", {"qualifier": "NOT"}))), ["OMIM:1"]), [stored])["HP:0011967"]
    assert denied["standing"] == "expected" and denied["basis"] == "literature" and denied["file"] == "excluded"
    # an expected term no rule reads is listed with the others that wait on a rule
    assert groups_of([], [], [], xrefs=(), expectations=[EXPECTED_LOW]) == {"nothing_to_read": ["HP:0011967"]}


def test_groups_that_do_not_add_up_are_reported():
    terms = hpo.parse_ontology(ONTOLOGY)
    annotations = phenotypes.annotated(hpo.parse_annotations(hpoa(("OMIM:1", "HP:0011967"), ("OMIM:1", "HP:0001337"))), ["OMIM:1"])
    groups = phenotypes.compare([read_entry(LOW_COPPER, 0.5, False), read_entry(URINE_RULE, 300.0, True)], [], annotations, terms)
    entry = {"condition": "condition-x@v1", "settable": True, "groups": groups, "rules": 2, "expected_terms": 2}
    assert phenotypes.adds_up(entry) == [] and phenotypes.adds_up({"condition": "condition-y@v1", "settable": False}) == []
    dropped = {**groups, "shown_not_annotated": []}
    assert "2 rules, and the rule groups hold 1 entries" in phenotypes.adds_up({**entry, "groups": dropped})[0]
    twice = {**groups, "nothing_to_read": groups["nothing_to_read"] + [{"hp": {"id": "HP:0011967", "label": "x"}, "systems": []}]}
    assert "1 in both" in phenotypes.adds_up({**entry, "groups": twice})[0]
    # every rule is named in the text and in the markdown alike, with its value
    whole = {**entry, "name": "A disease", "mondo": None, "xrefs": ["OMIM:1"], "sourced": True, "patients": "adults", "annotated_terms": 2, "literature_terms": 0, "differences": []}
    for said in ("\n".join(phenotypes.as_text([whole])), "\n".join(phenotypes.as_markdown([whole]))):
        assert "Decreased circulating copper concentration (HP:0011967): 0.5 mg, below 0.001 counts" in said
        assert "Increased urinary copper concentration (HP:0010839): 300 microgram/day, above 50 counts" in said and "Tremor" in said


def test_terms_without_a_rule_say_why():
    wanting = {"id": "phenotype-high-copper", "hp": {"id": "HP:0032254", "label": "Elevated circulating copper concentration"},
               "no_rule": {"reason": "needs_threshold", "why": "No upper limit found.", "observable": "Cu_plasma_total"}}
    unsourced = {**read_entry(URINE_RULE, 0, False), "status": "unsourced"}
    unreadable = {**read_entry(LOW_COPPER, 0, False), "status": "not_readable", "lacks": ["Cu_serum"]}
    terms = hpo.parse_ontology(ONTOLOGY)
    rows = hpo.parse_annotations(hpoa(("OMIM:1", "HP:0032254"), ("OMIM:1", "HP:0010839"), ("OMIM:1", "HP:0011967"), ("OMIM:1", "HP:0025321"), ("OMIM:1", "HP:0001337")))
    found = phenotypes.compare([unsourced, unreadable], [{**wanting, "version": 1}, {**LIVER_LEFT, "version": 1}], phenotypes.annotated(rows, ["OMIM:1"]), terms)
    assert found["needs_threshold"][0]["observable"] == "Cu_plasma_total" and found["unsourced"][0]["hp"]["id"] == "HP:0010839"
    assert found["not_readable"][0]["lacks"] == ["Cu_serum"] and found["not_attempted"][0]["under"] == "Abnormality of the liver"
    assert found["nothing_to_read"][0]["systems"] == ["Abnormality of the nervous system"]
    assert phenotypes.by_system(found["nothing_to_read"]) == {"Abnormality of the nervous system": found["nothing_to_read"]}


def test_a_condition_with_no_disease_to_look_up_lists_what_it_shows_and_calls_nothing_a_hit():
    found = phenotypes.compare([read_entry(LIVER_RULE, 12.0, True), read_entry(LOW_COPPER, 0.5, False)], [], None, hpo.parse_ontology(ONTOLOGY))
    assert [e["hp"]["id"] for e in found["shown_not_annotated"]] == ["HP:0025321"] and [e["hp"]["id"] for e in found["not_shown_not_annotated"]] == ["HP:0011967"]
    assert not found["shown_expected"] and not found["missed"]


def test_the_comparison_of_a_model_runs_each_condition_and_is_not_stored(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321"), ("OMIM:277900", "HP:0011967", {"frequency": "4/5"}), ("OMIM:277900", "HP:0001337"), ("OMIM:277900", "HP:0001394")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    before = sorted(path.relative_to(root) for path in root.rglob("*.yaml"))
    (wilson,) = phenotypes.comparison(root, "copper", "condition-wilson")
    assert sorted(path.relative_to(root) for path in root.rglob("*.yaml")) == before  # worked out, nothing written
    assert [e["hp"]["id"] for e in wilson["groups"]["shown_expected"]] == ["HP:0025321"] and wilson["groups"]["shown_expected"][0]["value"] > 2
    assert [e["hp"]["id"] for e in wilson["groups"]["missed"]] == ["HP:0011967"] and wilson["groups"]["missed"][0]["against"]["frequency"] == ["4/5"]
    assert [e["hp"]["id"] for e in wilson["groups"]["not_attempted"]] == ["HP:0001394"] and wilson["annotated_terms"] == 4 and wilson["shown_in_health"] == []
    assert wilson["rules"] == 3 and wilson["expected_terms"] == 4 and wilson["literature_terms"] == 0 and phenotypes.adds_up(wilson) == []
    text, table = "\n".join(phenotypes.as_text([wilson])), phenotypes.as_markdown([wilson])
    assert "Shown, as expected: 1" in text and "Copper accumulation in liver (HP:0025321)" in text and "times healthy, above 2 counts" in text and "[4 of 5 patients in 1 paper: near the line of 5 examined, so this standing rests on that convention; frequency 4/5]" in text
    assert table[4].startswith("| Wilson disease | 3 | 1 | 1 |") and any(line.startswith("- Not attempted (1): Cirrhosis") for line in table)
    assert any(line.startswith("| Wilson disease | 4 | 4 | 0 | 0 | 2 |") for line in table)
    with pytest.raises(KeyError, match="no condition"):
        phenotypes.comparison(root, "copper", "condition-none")
    # a rule that is shown in health is reported as a fault of the rule or the model
    records.append(root, "phenotypes", {**LOW_COPPER, "threshold": 1000, "written_by": "hand", "created": "2026-12-29"})
    (again,) = phenotypes.comparison(root, "copper")
    assert [e["hp"]["id"] for e in again["shown_in_health"]] == ["HP:0011967"]


def test_a_condition_or_rule_can_be_cited_and_a_stale_term_is_a_fault(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321")))
    phenotypes.record(root, phenotype_file(root), "hand", read_paper)
    citation, _ = literature.cite(root, finding(target={"kind": "phenotypes", "id": "phenotype-liver-copper"}, relation="supports"), None, "reader", read_paper)
    assert citation["target"] == {"kind": "phenotypes", "id": "phenotype-liver-copper"}
    records.append(root, "conditions", {**WILSON_CONDITION, "xrefs": ["OMIM:1"], "model": "copper", "written_by": "hand", "created": "2026-12-29"})
    records.append(root, "phenotypes", {**LIVER_RULE, "hp": {"id": "HP:0025321", "label": "An older label"}, "written_by": "hand", "created": "2026-12-29"})
    faults = phenotypes.faults(root)
    assert any("no rows for OMIM:1" in fault for fault in faults) and any("is not 'An older label'" in fault for fault in faults)


def test_the_library_s_conditions_and_rules_are_sourced_and_name_current_terms():
    """The stored conditions and phenotypes, against the recorded release. Runs nothing."""
    library = REPO / "library"
    recorded_release(library, hpo.ANNOTATIONS, hpo.ONTOLOGY, *mondo.DATASETS)
    assert phenotypes.faults(library) == []
    rules = [p for p in records.latest(library, "phenotypes") if "no_rule" not in p]
    assert rules and all(len(literature.citations_of(library, "phenotypes", rule["id"])) >= 1 for rule in rules)
    assert {c["id"] for c in records.latest(library, "conditions") if not c["settable"]} == {"condition-acrodermatitis-enteropathica"}


def test_a_flux_definition_names_the_substance_that_leaves_the_body():
    from mech_vivarium import definitions
    flux = {"reaction": "bile", "readable_as": "J_biliary", "label": "bile", "meaning": "copper excreted in bile", "from": "liver",
            "to": "stool", "units": "mg/day", "measured_as": "faecal copper"}
    definitions.check([{**flux, "leaves_body": "copper"}], {"bile"}, {"J_biliary"})
    with pytest.raises(ValueError, match="names the substance"):
        definitions.check([{**flux, "leaves_body": True}], {"bile"}, {"J_biliary"})


def test_site_counts_a_model_with_the_components_it_reads_from(tested):
    # The liver reads what the intestine absorbs. A model record that lists only the liver still runs with the intestine.
    records.append(tested, "models", {"id": "liver-only", "name": "Liver", "components": [HEPATIC], "created": "2026-12-29"})
    data = site.build_data(tested, "liver-only")
    assert data["model_listed"] == [HEPATIC]
    assert {reference.rpartition("@v")[0] for reference in data["model"]} == {INTESTINE, HEPATIC}


# --- the library browser: one system in modules -----------------------------------------------

@pytest.fixture(scope="session")
def system_drawn():
    """What the browser draws of the repository's own library: the components of the system and the diagrams of them."""
    library = REPO / "library"
    system = modules.system(library, "copper")
    structures = {records.ref(c): site.structure(library, c) for c in system}
    return system, structures, site.system_view(library, system, structures)


def test_models_that_need_each_other_are_one_system():
    library = REPO / "library"
    ids = {model: {c["id"] for c in modules.system(library, model)} for model in ("copper", "zinc", "iron")}
    assert ids["copper"] == ids["zinc"] and {"zinc-systemic", "zinc-plasma-and-balance", "copper-brain-copper"} <= ids["copper"]
    # The mouse iron model reads from the system and nothing in the system reads from it.
    assert ids["iron"] - ids["copper"] == {"biomodels-biomd0000000736"}


def test_every_component_of_the_system_is_in_exactly_one_module_or_the_rail(system_drawn):
    system, _, view = system_drawn
    placed = [i for entry in [*view["modules"], *view["rail"]] for i in entry["components"]]
    assert sorted(placed) == sorted(c["id"] for c in system)
    alternatives = [c for c in records.latest(REPO / "library", "components") if c.get("alternative_to") in placed]
    assert alternatives and all(view["module_of"][c["id"]] == view["module_of"][c["alternative_to"]] for c in alternatives)


def test_a_component_in_no_module_or_in_two_stops_the_build(root, components):
    entry = lambda i, *held: {"id": i, "name": i, "at": [0, 0], "components": list(held)}
    write = lambda **mapping: (root / modules.FILE).write_text(yaml.safe_dump({"modules": [], "rail": [], "genes": {}, **mapping}))
    assert modules.placement(root, components)["modules"][0]["components"] == [INTESTINE, HEPATIC]  # none declared: one module
    write(modules=[entry("gut", INTESTINE)])
    with pytest.raises(ValueError, match=f"in no module: \\['{HEPATIC}'\\]"):
        modules.placement(root, components)
    write(modules=[entry("gut", INTESTINE, HEPATIC)], rail=[entry("genes", HEPATIC)])
    with pytest.raises(ValueError, match="in more than one module"):
        modules.placement(root, components)
    write(modules=[entry("gut", INTESTINE, HEPATIC, "copper-spleen")])
    with pytest.raises(ValueError, match="not in the library: \\['copper-spleen'\\]"):
        modules.placement(root, components)
    write(modules=[entry("gut", INTESTINE), entry("liver", HEPATIC)])
    assert [m["id"] for m in modules.placement(root, components)["modules"]] == ["gut", "liver"]


def test_what_passes_between_modules_and_out_of_the_body_is_read_from_the_model(system_drawn):
    _, _, view = system_drawn
    flows = {(f["from"], f["to"], f["substance"]) for f in view["flows"]}
    assert {("gut", "liver-plasma", "copper"), ("liver-plasma", "brain", "copper"), ("brain", "liver-plasma", "copper"), ("gut", "zinc", "zinc"),
            ("zinc", "gut", "zinc"), (None, "gut", "copper"), (None, "gut", "zinc")} <= flows
    assert len(view["flows"]) == len({f["id"] for f in view["flows"]}) and (None, "brain", "copper") not in flows  # what crosses is not also intake
    # Every flux a definition says leaves the body is on one route out, except those of a labelled dose.
    declared = {(d["component"], f["reaction"]) for d in records.latest(REPO / "library", "definitions") for f in d["fluxes"]
                if f.get("leaves_body") and not modules.is_tracer(f["leaves_body"]) and d["component"] in view["module_of"]
                and any(d["component"] in m["components"] for m in view["modules"])}
    assert {tuple(flux) for f in view["flows"] if f["to"] is None for flux in f["fluxes"]} == declared
    assert view["substances"]["Cu_brain"] == "copper" and view["substances"]["Zn_deep"] == "zinc" and view["substances"]["Zn_label_deep"] == "labelled zinc"
    assert "hepatocyte_mass" not in view["substances"]


def test_a_gene_the_equation_reads_is_told_from_one_only_named(system_drawn):
    _, _, view = system_drawn
    liver = view["dials"][HEPATIC]
    assert liver["bile"] == {"ATP7B": ["ATP7B_activity", "ATP7B_function"], "COMMD1": ["COMMD1_function"]}  # and not ATOX1, which is named on it
    assert "ATP7B_to_bile" not in liver       # ATP7B is named on it; its rate does not read ATP7B
    assert "ATP7B" in liver["hep_out"]        # not named on it; its rate does
    assert liver["Cp_load"]["CP"] == ["CP_function"]  # through the person's ceruloplasmin message, which the rail holds


def test_pools_joined_to_two_substances_are_refused(root, components):
    shape = {c["id"]: site.structure(root, c) for c in components}
    fluxes = {HEPATIC: {"bile": {"leaves_body": "copper"}, "urine": {"leaves_body": "zinc"}}}
    with pytest.raises(ValueError, match="different substances"):
        modules.substances(components, shape, fluxes, [])


def test_the_diagrams_can_be_read(system_drawn):
    _, _, view = system_drawn
    drawn = [(name, p) for of in (view["panels"], view["component_panels"]) for name, panels in of.items() for p in panels]
    for name, panel in drawn:
        shapes = {"nodes": {n["id"]: n["box"] for n in panel["nodes"]}, "edges": {e["id"]: e for e in panel["edges"]}}
        assert layout.overlaps(shapes) == [], name
        assert panel["tangles"] == 0, name  # no flux crosses another or runs behind a box
    boxes = [entry["box"] for entry in [*view["modules"], *view["rail"]]]
    assert not any(layout.overlap(a, b) for i, a in enumerate(boxes) for b in boxes[:i])
    left, right = min(b[0] for b in boxes[:len(view["modules"])]), max(b[2] for b in boxes)
    for flow in view["flows"]:
        if flow["from"] is None:
            assert flow["points"][0][0] < left
        if flow["to"] is None:
            assert flow["points"][-1][0] > right


def test_a_layout_is_the_same_every_time():
    edges = [{"id": f"e{i}", "from": a, "to": b, "label": "moves", "extra": 1} for i, (a, b) in enumerate(["ab", "bc", "ca", "ad", "da", "be"])]
    nodes = [{"id": i} for i in "abcde"]
    first = layout.flux_layout(nodes, edges)
    layout._flux_layout.cache_clear()
    assert layout.flux_layout(nodes, edges) == first and first["tangles"] == 0
    # A flux through a third box, and two that cross, both count.
    assert layout.tangles({"a": (0, 0), "b": (1, 0), "c": (2, 0)}, [("a", "c")]) == 1
    assert layout.tangles({"a": (0, 0), "b": (1, 1), "c": (1, 0), "d": (0, 1)}, [("a", "b"), ("c", "d")]) == 1


def outcome_numbers(root, counts):
    outcomes = [entry["outcome"] for entry in pull_requests.outcomes(root).values()]
    tests = counts["tests"]
    assert (tests["live"], tests["live_agree"]) == (len(outcomes), outcomes.count("agrees"))
    assert tests["agrees"] + tests["disagrees_unresolved"] + tests["uninformative"] + tests["elsewhere"] == len(outcomes)


def test_the_numbers_on_the_overview_are_those_of_mech_outcomes(tested):
    data = site.build_data(tested)
    outcome_numbers(tested, data["counts"])
    page, _ = site.split_history(data)
    listed = {i: versions[0]["outcome"] for i, versions in page["records"]["tests"].items()}  # what the page itself counts
    assert listed == {i: entry["outcome"] for i, entry in pull_requests.outcomes(tested).items()}
    claims = data["counts"]["claims"]
    assert claims["compared"] + claims["not_testable"] + claims["untried"] == claims["live"] == len(page["records"]["claims"])


def test_the_numbers_for_the_repositorys_library_are_those_of_mech_outcomes():
    library = REPO / "library"
    outcome_numbers(library, site.counts(library, modules.system(library, "copper")))


def test_every_record_is_listed_in_one_place(tested):
    data = site.build_data(tested)
    page, _ = site.split_history(data)
    known = {"model", modules.SEVERAL, modules.NONE}
    for kind in ("claims", "tests", "assumptions", "work"):
        for i in page["records"][kind]:
            module, component = data["homes"][i]
            assert module in known and (component is None or component in data["records"]["components"])
    wilson = next(t for t in records.latest(tested, "tests") if t["prediction"] and t["prediction"]["observable"] == "Cu_hepatocyte")
    assert data["homes"][wilson["id"]] == ["model", HEPATIC]  # by the component that writes what was read


def test_superseded_versions_are_beside_the_page_and_all_there(tested, tmp_path):
    accept(tested, swap(SATURABLE))
    data = site.build_data(tested)
    page, pieces = site.split_history(data)
    assert [v["version"] for v in page["records"]["components"][HEPATIC]] == [2] and f"{HEPATIC}@v1" not in page["model_source"]
    piece = pieces[page["history"]["components"][HEPATIC]]
    assert [v["version"] for v in piece["records"]["components"][HEPATIC]] == [1, 2] and f"{HEPATIC}@v1" in piece["model_source"]
    for kind, found in data["records"].items():  # nothing is lost between the two
        for i, versions in found.items():
            where = page["history"][kind].get(i)
            assert (pieces[where]["records"][kind][i] if where is not None else page["records"][kind][i]) == versions

    out = site.build(tested, tmp_path / "site" / "copper.html")
    folder = out.parent / "copper-history"
    assert {path.name for path in folder.iterdir()} == {f"{n}.js" for n in range(len(pieces))}
    (folder / "99.js").write_text("of an earlier build")
    site.build(tested, out)
    assert not (folder / "99.js").exists()
    assert (folder / "0.js").read_text().startswith("HISTORY(0,")


# --- the library browser: conditions and phenotype terms ---------------------------------------

def test_a_time_course_at_a_coupling_interval_ends_where_the_run_ends(root, components):
    series = composite.trajectory(root, components, perturbation=WILSON, duration=100, interval=30)
    end = composite.run(root, components, perturbation=WILSON, duration=100, interval=30)
    assert series["time"] == [0.0, 30.0, 60.0, 90.0, 100.0]  # a point after each interval, and the end of the run
    for arm in ("healthy", "perturbed"):
        assert {name: values[-1] for name, values in series[arm].items()} == end[arm]
    whole = composite.trajectory(root, components, perturbation=WILSON, duration=90, interval=30)
    assert whole["time"] == [0.0, 30.0, 60.0, 90.0]
    assert {name: values[-1] for name, values in whole["perturbed"].items()} == composite.run(root, components, perturbation=WILSON, duration=90, interval=30)["perturbed"]


def test_the_counts_of_a_comparison_are_data_and_the_markdown_is_written_from_them(root):
    with_hpo(root, hpoa(("OMIM:277900", "HP:0025321"), ("OMIM:277900", "HP:0011967", {"frequency": "4/5"}), ("OMIM:277900", "HP:0001337"), ("OMIM:277900", "HP:0001394"),
                        ("OMIM:201100", "HP:0001337")))
    phenotypes.record(root, phenotype_file(root, conditions=[WILSON_CONDITION, {**AE, "xrefs": ["OMIM:201100"]}],
                                           citations=[*phenotype_file(root)["citations"], basis("conditions", "condition-ae")]), "hand", read_paper)
    found = phenotypes.comparison(root, "copper")
    counted = phenotypes.summary(found)
    ae, wilson = counted["rules"]
    assert counted["rule_columns"] == ["shown_expected", "missed", "shown_not_annotated"] and counted["term_columns"] == list(phenotypes.TERM_GROUPS)
    assert ae == {"condition": "condition-ae@v1", "name": "Acrodermatitis enteropathica", "settable": False}
    assert wilson["rules"] == 3 and wilson["counts"] == {"shown_expected": 1, "missed": 1, "shown_not_annotated": 1}
    entry = found[1]
    assert wilson["counts"] == {name: len(entry["groups"][name]) for name in counted["rule_columns"]}
    terms = counted["terms"][1]
    assert terms["expected_terms"] == 4 and terms["annotated_terms"] == 4 and terms["literature_terms"] == 0 and terms["both"] == 0
    assert terms["under_rule"] == len(phenotypes.answered(entry["groups"])) == 2 and terms["counts"] == {name: len(entry["groups"][name]) for name in phenotypes.TERM_GROUPS}
    assert "under_rule" not in counted["terms"][0] and counted["terms"][0]["expected_terms"] == 1
    assert counted["near_line_misses"] == [{"condition": "condition-wilson@v1", "name": "Wilson disease", "hp": LOW_COPPER["hp"], "seen": 4, "examined": 5}]
    table = phenotypes.as_markdown(found)
    assert "| Wilson disease | 3 | 1 | 1 | 1 |" in table and "| Acrodermatitis enteropathica | not settable | | | |" in table
    assert "| Wilson disease | 4 | 4 | 0 | 0 | 2 | 0 | 1 | 0 | 1 |" in table and "| Acrodermatitis enteropathica | 1 | 1 | 0 | 0 | not settable | | | | |" in table
    assert any(line.endswith("Wilson disease: Decreased circulating copper concentration (4 of 5).") for line in table)


def test_settings_lead_to_the_condition_that_has_them():
    gene = lambda factor: {"component": "genes", "parameter": "ATP7B_germline", "factor": factor}
    wilson = {"id": "condition-wilson", "settings": [gene(0.02)]}
    zinc = {"id": "condition-zinc", "settings": [{"component": "gut", "parameter": "diet_Zn", "value": 150}]}
    unset = {"id": "condition-unset", "settings": []}
    found = lambda settings: site.matching_conditions(settings, [wilson, zinc, unset])
    assert found([gene(0.02)]) == [{"condition": "condition-wilson", "match": "same"}]
    assert found([{**gene(0.02), "factor": 0.020}]) == [{"condition": "condition-wilson", "match": "same"}]
    assert found([gene(0.02), {"component": "chelation", "parameter": "clearance", "factor": 30}]) == [{"condition": "condition-wilson", "match": "more"}]
    assert found([gene(0.5)]) == [{"condition": "condition-wilson", "match": "dial"}]
    assert found([{"component": "gut", "parameter": "diet_Zn", "factor": 150}]) == [{"condition": "condition-zinc", "match": "dial"}]  # a factor is not a value
    assert found([{"component": "gut", "parameter": "diet_Cu", "factor": 2}]) == [] and found([]) == []


def test_a_reading_is_placed_at_the_pools_and_fluxes_it_comes_from(system_drawn):
    system, structures, view = system_drawn
    shape = {component["id"]: structures[records.ref(component)] for component in system}
    fluxes = {d["component"]: {f["reaction"]: f for f in d["fluxes"]} for d in records.latest(REPO / "library", "definitions")}
    at = lambda observable: modules.read_at(system, shape, fluxes, observable)
    assert at("Cu_serum") == {"pools": [[HEPATIC, "Cu_plasma_Cp"], [HEPATIC, "Cu_plasma_fast"], [HEPATIC, "Cu_plasma_slow"]], "fluxes": []}  # a concentration: the pools it is computed from
    assert at("Cu_serum_NCC")["pools"] == [[HEPATIC, "Cu_plasma_fast"], [HEPATIC, "Cu_plasma_slow"]] and at("Cu_serum_NCC")["fluxes"] == []  # not the urine those pools feed
    assert at("Cu_urine_24h") == {"pools": [], "fluxes": [[HEPATIC, "urine"], [HEPATIC, "urine_slow"]]}  # an amount in a day: the fluxes out of the body
    assert at("Cu_liver_dry")["pools"] and all(component == HEPATIC for component, _ in at("Cu_liver_dry")["pools"])
    assert at("CRP_serum") == {"pools": [["copper-oestrogen-status", "CRP_serum"]], "fluxes": []}  # a pool read as it is
    assert at("Zn_serum")["pools"] == [["zinc-systemic", "Zn_plasma"]]
    assert at("no_such_observable") == {"pools": [], "fluxes": []}


FREQUENCIES = "".join(f"\n[Term]\nid: {term_id}\nname: {name}\n" for term_id, name in (
    ("HP:0040280", "Obligate"), ("HP:0040281", "Very frequent"), ("HP:0040282", "Frequent"), ("HP:0040283", "Occasional"), ("HP:0040284", "Very rare"), ("HP:0040285", "Excluded")))


def grouped(entry):
    """Which rule or term is in which group of one condition's comparison."""
    return {name: [e.get("rule") or e["hp"]["id"] for e in found] for name, found in entry["groups"].items()} if entry["settable"] else None


def test_the_page_holds_the_comparison_and_runs_each_condition_as_the_comparison_does(tested, tmp_path_factory):
    with_hpo(tested, hpoa(("OMIM:277900", "HP:0025321"), ("OMIM:277900", "HP:0011967", {"frequency": "4/5"}), ("OMIM:277900", "HP:0001337", {"frequency": "HP:0040283"}),
                          ("OMIM:277900", "HP:0001394"), ("OMIM:277900", "HP:0010836", {"frequency": "HP:0040281"})), ontology=ONTOLOGY + FREQUENCIES)
    phenotypes.record(tested, phenotype_file(tested, conditions=[WILSON_CONDITION, AE], citations=[*phenotype_file(tested)["citations"], basis("conditions", "condition-ae")]), "hand", read_paper)
    data = site.build_data(tested)
    view, found = data["conditions"], phenotypes.comparison(tested, "copper")
    (model,) = view["models"]
    assert model["id"] == "copper" and model["in_system"] and model["summary"] == phenotypes.summary(found)
    assert [grouped(entry) for entry in model["comparison"]] == [grouped(entry) for entry in found]
    assert json.loads(json.dumps(model["comparison"])) == json.loads(json.dumps(found))  # to the last digit: nothing is worked out a second way
    assert view["totals"] == {"conditions": 2, "settable": 1, "shown_expected": 1, "missed": 1}
    assert data["counts"]["conditions"] == 2 and data["counts"]["phenotypes"] == 4 and data["counts"]["expectations"] == 0
    assert view["titles"] == phenotypes.TITLES and view["short"] == phenotypes.SHORT and view["rule_groups"] == list(phenotypes.RULE_GROUPS)
    # the condition is run with its own settings, length and coupling interval, so the time course ends on what the comparison read
    assert set(view["runs"]) == {"condition-wilson"}
    run, wilson = view["runs"]["condition-wilson"], found[1]
    assert run["perturbation"] == WILSON and run["duration"] == 3650.0 and run["interval"] == 10.0 and run["series"]["time"][-1] == 3650.0 and len(run["series"]["time"]) == 366
    end = {arm: {name: values[-1] for name, values in run["series"][arm].items()} for arm in ("healthy", "perturbed")}
    values = {entry["hp"]["id"]: entry["value"] for name in phenotypes.RULE_GROUPS for entry in wilson["groups"][name]}
    assert values == {"HP:0025321": end["perturbed"]["Cu_hepatocyte"] / end["healthy"]["Cu_hepatocyte"], "HP:0010839": 1000 * end["perturbed"]["J_urinary"], "HP:0011967": end["perturbed"]["Cu_plasma_total"]}
    # where each rule's reading is taken on the diagrams, and the terms no rule reads with the most commonly annotated first
    assert view["reads"]["phenotype-liver-copper"]["components"] == [HEPATIC] and view["reads"]["phenotype-liver-copper"]["modules"] == ["model"]
    assert view["reads"]["phenotype-liver-left"] == {"observables": [], "written": [], "pools": [], "fluxes": [], "components": [], "modules": []}
    assert [term["hp"]["id"] for term in view["to_build"]["condition-wilson"]] == ["HP:0001337"] == [term["hp"]["id"] for term in wilson["groups"]["nothing_to_read"]]
    assert view["to_build"]["condition-wilson"][0]["cells"] == ["Occasional"] and view["to_build"]["condition-wilson"][0]["share"] == 0.29
    assert view["frequency_terms"]["HP:0040281"] == {"label": "Very frequent", "share": [0.8, 0.99]}
    # the scenario the stored tests ran is the condition's own settings, and the page says so
    assert data["scenarios"][0]["conditions"] == [{"condition": "condition-wilson", "match": "same"}]
    html = site.build(tested, tmp_path_factory.mktemp("site") / "index.html").read_text()
    assert '["conditions", "Conditions"]' in html  # in the navigation
    for page in ("  conditions: () =>", "  conditions: c =>", "  phenotypes: () =>", "  phenotypes: p =>", "  expectations: () =>", "  expectations: x =>"):
        assert page in html


def test_the_terms_to_build_come_most_commonly_annotated_first():
    terms = {"HP:0040281": {"label": "Very frequent"}, "HP:0040283": {"label": "Occasional"}}
    term = lambda label, standing, *cells: {"hp": {"id": label, "label": label}, "standing": standing, "frequency": list(cells), "systems": []}
    ordered = site._to_build([term("rare", "reported", "HP:0040283"), term("unstated", "expected"), term("half", "expected", "6/12"), term("usual", "expected", "HP:0040281", "2/9"),
                              term("one case", "reported", "1/1")], terms)
    assert [entry["hp"]["label"] for entry in ordered] == ["usual", "half", "unstated", "one case", "rare"]
    assert ordered[0]["cells"] == ["Very frequent", "2/9"] and ordered[0]["share"] == 0.99 and ordered[2]["share"] is None


def test_a_library_with_no_conditions_has_a_page_without_them(tested):
    view = site.build_data(tested)["conditions"]
    assert view["models"] == [] and view["runs"] == {} and view["totals"]["conditions"] == 0 and view["titles"] == phenotypes.TITLES


def test_a_condition_run_in_periods_stops_the_build(tested):
    with_hpo(tested, hpoa(("OMIM:277900", "HP:0025321")), ontology=ONTOLOGY + FREQUENCIES)
    in_periods = {**WILSON_CONDITION, "run": {"periods": [{"days": 100.0, "interval_days": 10.0}]}}
    phenotypes.record(tested, phenotype_file(tested, conditions=[in_periods]), "hand", read_paper)
    with pytest.raises(ValueError, match="draws a condition's run only when it is one period"):
        site.build_data(tested)


def test_the_page_s_conditions_are_what_mech_phenotypes_gives_for_the_repository_s_library(system_drawn):
    """Every group and count the page shows for a condition, against the functions behind ``mech phenotypes``."""
    library = REPO / "library"
    recorded_release(library, hpo.ANNOTATIONS, hpo.ONTOLOGY, *mondo.DATASETS)
    system, structures, drawn = system_drawn
    view = site.conditions_view(library, system, structures, drawn)
    conditions = {condition["id"]: condition for condition in records.latest(library, "conditions")}
    assert {model["id"] for model in view["models"]} == {condition["model"] for condition in conditions.values()}
    seen = []
    for model in view["models"]:
        found = phenotypes.comparison(library, model["id"])
        assert [grouped(entry) for entry in model["comparison"]] == [grouped(entry) for entry in found]
        assert json.loads(json.dumps(model["comparison"])) == json.loads(json.dumps(found))
        assert model["summary"] == phenotypes.summary(found) and all(phenotypes.adds_up(entry) == [] for entry in model["comparison"])
        # the tables of `mech phenotypes --markdown`, row for row, from the counts the page is given
        table, counted = [[cell.strip() for cell in line.strip("|").split("|")] for line in phenotypes.as_markdown(found)], model["summary"]
        for row in counted["rules"]:
            cells = [str(row["rules"]), *(str(row["counts"][name]) for name in counted["rule_columns"])] if row["settable"] else ["not settable", *("" for _ in counted["rule_columns"])]
            assert [row["name"], *cells] in table
        for row in counted["terms"]:
            start = [row["name"], str(row["expected_terms"]), "none" if row["annotated_terms"] is None else str(row["annotated_terms"]), str(row["literature_terms"]), str(row["both"])]
            cells = [str(row["under_rule"]), *(str(row["counts"][name]) for name in counted["term_columns"])] if row["settable"] else ["not settable", *("" for _ in counted["term_columns"])]
            assert [*start, *cells] in table
        for entry in model["comparison"]:
            condition = conditions[entry["condition"].rpartition("@v")[0]]
            seen.append(condition["id"])
            if not entry["settable"]:
                assert condition["id"] not in view["runs"] and condition["id"] not in view["to_build"]
                continue
            # the time course is the condition's own run: its last point is the value each rule was read at
            run = view["runs"][condition["id"]]
            assert run["perturbation"] == condition["settings"] and run["duration"] == condition["run"]["duration_days"] and run["interval"] == condition["run"]["interval_days"]
            assert run["series"]["time"][-1] == condition["run"]["duration_days"]
            for name in phenotypes.RULE_GROUPS:
                for rule in entry["groups"][name]:
                    reading = records.read_ref(library, "phenotypes", rule["rule"])["reading"]
                    if "value" in rule and not set(reading) & {"over", "times"}:
                        assert rule["value"] == run["series"]["perturbed"][reading["observable"]][-1] * reading.get("scale", 1.0)
            assert sorted(term["hp"]["id"] for term in view["to_build"][condition["id"]]) == sorted(term["hp"]["id"] for term in entry["groups"]["nothing_to_read"])
    assert sorted(seen) == sorted(conditions) and view["totals"]["conditions"] == len(conditions) == site.counts(library, system)["conditions"]
    assert view["totals"]["settable"] == sum(condition["settable"] for condition in conditions.values()) == len(view["runs"])
    for name in ("shown_expected", "missed"):
        assert view["totals"][name] == sum(len(entry["groups"][name]) for model in view["models"] for entry in model["comparison"] if entry["settable"])
    # every rule that reads something the system writes is placed on a diagram, in a module that exists
    placed = {entry["id"] for entry in [*drawn["modules"], *drawn["rail"]]}
    for phenotype in records.latest(library, "phenotypes"):
        reads = view["reads"][phenotype["id"]]
        if "reading" in phenotype and all(reads["written"]):
            assert reads["pools"] or reads["fluxes"], phenotype["id"]
        assert set(reads["modules"]) <= placed
    assert view["genes"]["condition-wilson-disease"] == ["ATP7B"] and view["genes"]["condition-zinc-150-mg-a-day"] == []
