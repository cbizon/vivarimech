"""Comparing an alternative component with the model it would replace.

An alternative is judged on the tests of the model: each one that depends on the base
component is run again with the alternative swapped in. The result is one comparison record
per alternative. It lists the tests where the alternative and the model come out differently,
which are the evidence for choosing between them, and counts the rest.

The runs are not stored as tests. A comparison can be computed again exactly from the two
components and the model's tests, and it is, whenever either side changes.
"""

import datetime
import json

from mech_vivarium import records
from mech_vivarium.runner import execute_many, inputs_for, run_metadata


def _alternative_ids(root) -> set[str]:
    return {component["id"] for component in records.latest(root, "components") if component.get("alternative_to")}


def model_tests(root, base_id: str | None = None, live: list[dict] | None = None) -> list[dict]:
    """Live tests of the model itself that were run; with ``base_id``, those that depend on it.

    ``live`` is the result of an earlier call without ``base_id``, to save reading the tests again.
    """
    if live is None:
        alternatives = _alternative_ids(root)
        live = [test for test in records.latest(root, "tests")
                if test["prediction"] and not alternatives & {r.rpartition("@v")[0] for r in test["compares"]["model"]}]
    if base_id is None:
        return live
    return [test for test in live if base_id in {r.rpartition("@v")[0] for r in test["run"]["depends_on"]}]


def swapped_spec(spec: dict, base_id: str, alternative_id: str) -> dict:
    """A test's spec with the alternative in place of the base component."""
    swapped = json.loads(json.dumps(spec))
    swapped["model"] = [alternative_id if component_id == base_id else component_id for component_id in spec["model"]]
    for arm in ("perturbation", "reference"):
        for setting in swapped["conditions"].get(arm) or []:
            if setting["component"] == base_id:
                setting["component"] = alternative_id
    return swapped


def _value(test: dict, prediction: dict):
    method = test["method"]
    return prediction[method["arm"]] if method["kind"] == "value_range" else prediction["ratio"]


def _prepare(root, alternative: dict, live: list[dict] | None = None) -> dict:
    """The runs a comparison needs: one per test of the model that depends on the base."""
    base = records.read(root, "components", alternative["alternative_to"])
    tests = model_tests(root, base["id"], live)
    jobs, runnable, not_runnable, memo = [], [], [], {}
    for test in tests:
        try:
            jobs.append((inputs_for(root, swapped_spec(test["run"]["inputs"]["spec"], base["id"], alternative["id"]), memo)[1], ()))
            runnable.append(test)
        except KeyError as problem:
            not_runnable.append({"test": records.ref(test), "why": str(problem)})
    return {"alternative": alternative, "base": base, "tests": tests, "jobs": jobs, "runnable": runnable, "not_runnable": not_runnable}


def _record(root, prepared: dict, results: list[dict]) -> dict:
    alternative, base, tests = prepared["alternative"], prepared["base"], prepared["tests"]
    runnable, not_runnable = prepared["runnable"], list(prepared["not_runnable"])
    differs, same, agreeing = [], 0, 0
    for test, result in zip(runnable, results):
        if "error" in result:
            # The test perturbs something the alternative does not have, or reads what it does not write.
            not_runnable.append({"test": records.ref(test), "why": result["error"]})
            continue
        agreeing += result["outcome"] == "agrees"
        if result["outcome"] == test["outcome"]:
            same += 1
            continue
        differs.append({
            "test": records.ref(test), "claim": test["compares"]["claim"], "observable": test["prediction"]["observable"],
            "expected": test["observed"]["expected"],
            "model": {"value": _value(test, test["prediction"]), "outcome": test["outcome"]},
            "alternative": {"value": _value(test, result["prediction"]), "outcome": result["outcome"]},
        })
    return records.append(root, "comparisons", {
        "id": f"comparison-{alternative['id']}", "alternative": records.ref(alternative), "base": records.ref(base),
        "covers": sorted(records.ref(test) for test in tests),
        "summary": {"compared": len(tests) - len(not_runnable), "same": same, "differs": len(differs),
                    "alternative_agrees": agreeing, "model_agrees": sum(t["outcome"] == "agrees" for t in runnable),
                    "better": sum(d["alternative"]["outcome"] == "agrees" for d in differs),
                    "worse": sum(d["model"]["outcome"] == "agrees" for d in differs),
                    "not_runnable": len(not_runnable)},
        "differs": differs, "not_runnable": not_runnable, "run": run_metadata(),
        "created": datetime.date.today().isoformat(),
    })


def compare(root, alternative: dict) -> dict:
    """Run the model's tests against ``alternative`` and store the comparison."""
    prepared = _prepare(root, alternative)
    return _record(root, prepared, execute_many(root, prepared["jobs"], tolerate=True))


def latest_comparison(root, alternative: dict) -> dict | None:
    comparison_id = f"comparison-{alternative['id']}"
    return records.read(root, "comparisons", comparison_id) if records.versions(root, "comparisons", comparison_id) else None


def is_fresh(root, alternative: dict, comparison: dict | None, live: list[dict] | None = None) -> bool:
    """Whether a comparison still describes the alternative, the base and the model's tests as they stand."""
    if comparison is None or comparison["alternative"] != records.ref(alternative):
        return False
    base = records.read(root, "components", alternative["alternative_to"])
    return (comparison["base"] == records.ref(base)
            and comparison["covers"] == sorted(records.ref(test) for test in model_tests(root, base["id"], live)))


def undecided(root) -> list[dict]:
    return [c for c in records.latest(root, "components") if c.get("alternative_to") and not c.get("adopted_as")]


def out_of_date(root) -> list[dict]:
    """Undecided alternatives whose comparison is missing or no longer describes the library."""
    live = model_tests(root)
    return [alternative for alternative in undecided(root)
            if not is_fresh(root, alternative, latest_comparison(root, alternative), live)]


def refresh(root) -> list[dict]:
    """Compute the comparison of every undecided alternative whose comparison is missing or out of date.

    All their runs go to one pool of worker processes, so the cost of starting the workers and
    loading the simulation libraries is paid once however many alternatives there are.
    """
    live = model_tests(root)
    prepared = [_prepare(root, alternative, live) for alternative in undecided(root)
                if not is_fresh(root, alternative, latest_comparison(root, alternative), live)]
    results = execute_many(root, [job for each in prepared for job in each["jobs"]], tolerate=True)
    written, start = [], 0
    for each in prepared:
        written.append(_record(root, each, results[start:start + len(each["jobs"])]))
        start += len(each["jobs"])
    return written


def separating(root, alternative: dict) -> list[dict]:
    """Tests on which the alternative and the model differ, from its latest comparison."""
    comparison = latest_comparison(root, alternative)
    return comparison["differs"] if comparison else []
