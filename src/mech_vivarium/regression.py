"""Regression check: what would a proposed change do to stored tests?

A proposal is ``{"id", "reason", "changes": [...]}``. Each change is either

- ``{"component", "parameter", "value"}``: a new value for a parameter, or
- ``{"replace", "with"}``: one component swapped for a named alternative.

(``change: {...}`` is accepted for a single change.) All changes in a proposal are
applied together, so two changes that are each sound and incompatible together show
up as one report, not two clean ones.

The check finds the stored tests that depend on a touched component, re-runs each
from its stored inputs with the changes applied to both arms, and reports every test
as unchanged, newly disagreeing or newly agreeing. Nothing is accepted here; see
``changes.accept``.
"""

from mech_vivarium import composite, records
from mech_vivarium.runner import execute_many, run_metadata


def proposal_changes(proposal: dict) -> list[dict]:
    changes = proposal.get("changes") or [proposal["change"]]
    for change in changes:
        if not ({"component", "parameter", "value"} == change.keys() or {"replace", "with"} == change.keys()):
            raise ValueError(f"a change is {{component, parameter, value}} or {{replace, with}}, got {change}")
    return changes


def touched(changes: list[dict]) -> set[str]:
    return {change.get("component") or change["replace"] for change in changes}


def _describe(root, change: dict) -> dict:
    if "replace" in change:
        base = records.read(root, "components", change["replace"])
        alternative = records.read(root, "components", change["with"])
        if alternative.get("alternative_to") != base["id"]:
            raise ValueError(f"{alternative['id']} is not recorded as an alternative to {base['id']}")
        return {"replace": records.ref(base), "with": records.ref(alternative),
                "assumptions": alternative.get("differs_by") or []}
    component = records.read(root, "components", change["component"])
    return {
        "component": records.ref(component), "parameter": change["parameter"],
        "from": composite.parameter_value(root, component, change["parameter"]), "to": float(change["value"]),
        "assumptions": [
            assumption["id"] for assumption in records.latest(root, "assumptions")
            if (assumption.get("parameter") or {}).get("component") == component["id"]
            and assumption["parameter"]["name"] == change["parameter"]
        ],
    }


def _judged(test: dict, result: dict) -> float:
    method = test["method"]
    return result["prediction"][method["arm"]] if method["kind"] == "value_range" else result["prediction"]["ratio"]


def _status(before: str, after: str) -> str:
    if before == after:
        return "unchanged"
    if after == "agrees":
        return "newly_agreeing"
    if before == "agrees":
        return "newly_disagreeing"
    raise ValueError(f"unexpected outcome transition {before} -> {after}")


def regress(root, proposal: dict) -> dict:
    changes = proposal_changes(proposal)
    described = [_describe(root, change) for change in changes]
    components = touched(changes)

    # A run against a named alternative is a comparison between models. It is re-run and reported,
    # but it is counted apart: a change to the model is judged on the tests of the model.
    alternatives = {c["id"] for c in records.latest(root, "components") if c.get("alternative_to")}
    rerun, not_dependent, dependent = [], [], []
    for test in records.latest(root, "tests"):
        depends = {reference.rpartition("@v")[0] for reference in test["run"]["depends_on"]}
        (dependent if components & depends else not_dependent).append(test)
    not_dependent = [records.ref(test) for test in not_dependent]
    # Each dependent test is run as stored and with the change. All runs are independent.
    results = execute_many(root, [(test["run"]["inputs"], extra) for test in dependent for extra in ((), tuple(changes))])
    for index, test in enumerate(dependent):
        before, after = results[2 * index], results[2 * index + 1]
        if before["outcome"] != test["outcome"]:
            raise RuntimeError(f"{records.ref(test)} no longer reproduces its stored outcome "
                               f"({test['outcome']} stored, {before['outcome']} now); fix that before regressing")
        rerun.append({
            "test": records.ref(test),
            "claim": test["compares"]["claim"],
            "observable": test["prediction"]["observable"],
            "expected": test["observed"]["expected"],
            # "value" is what the comparison judged: one arm's value for a value_range, else the ratio.
            "before": {"ratio": before["prediction"]["ratio"], "value": _judged(test, before), "outcome": before["outcome"]},
            "after": {"ratio": after["prediction"]["ratio"], "value": _judged(test, after), "outcome": after["outcome"]},
            "status": _status(before["outcome"], after["outcome"]),
            "against_alternative": bool(alternatives & {r.rpartition("@v")[0] for r in test["compares"]["model"]}),
        })

    summary = {status: sum(1 for entry in rerun if entry["status"] == status)
               for status in ("unchanged", "newly_disagreeing", "newly_agreeing")}
    summary["of_the_model"] = {status: sum(1 for entry in rerun if entry["status"] == status and not entry["against_alternative"])
                               for status in ("unchanged", "newly_disagreeing", "newly_agreeing")}
    return records.append(root, "regressions", {
        "id": proposal["id"],
        "proposal": proposal,
        "changes": described,
        "tests": rerun,
        "not_dependent": not_dependent,
        "summary": summary,
        "run": run_metadata(),
    })
