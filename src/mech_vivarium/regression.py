"""Regression check: what would a proposed parameter change do to stored tests?

A proposal is ``{"id", "reason", "change": {"component", "parameter", "value"}}``.
The check finds the stored tests that depend on the changed component, re-runs each
from its stored inputs with the change applied to both arms, and reports every test
as unchanged, newly disagreeing or newly agreeing.

Nothing is accepted here. Accepting a change would mean writing a new component
version; this only says what that would cost.
"""

from mech_vivarium import composite, records
from mech_vivarium.runner import execute, run_metadata


def _status(before: str, after: str) -> str:
    if before == after:
        return "unchanged"
    if after == "agrees":
        return "newly_agreeing"
    if before == "agrees":
        return "newly_disagreeing"
    raise ValueError(f"unexpected outcome transition {before} -> {after}")


def regress(root, proposal: dict) -> dict:
    change = proposal["change"]
    component = records.read(root, "components", change["component"])
    current = composite.parameter_value(root, component, change["parameter"])
    if current == 0:
        raise ValueError(f"{change['parameter']} is 0; the change cannot be expressed as a factor")
    multiplier = {"component": component["id"], "parameter": change["parameter"],
                  "factor": float(change["value"]) / current}

    rerun, not_dependent = [], []
    for test in records.latest(root, "tests"):
        if records.ref(component) not in test["run"]["depends_on"]:
            not_dependent.append(records.ref(test))
            continue
        before = execute(root, test["run"]["inputs"])
        if before["outcome"] != test["outcome"]:
            raise RuntimeError(f"{records.ref(test)} no longer reproduces its stored outcome "
                               f"({test['outcome']} stored, {before['outcome']} now); fix that before regressing")
        after = execute(root, test["run"]["inputs"], change=[multiplier])
        rerun.append({
            "test": records.ref(test),
            "claim": test["compares"]["claim"],
            "observable": test["prediction"]["observable"],
            "expected": test["observed"]["expected"],
            "before": {"ratio": before["prediction"]["ratio"], "outcome": before["outcome"]},
            "after": {"ratio": after["prediction"]["ratio"], "outcome": after["outcome"]},
            "status": _status(before["outcome"], after["outcome"]),
        })

    summary = {status: sum(1 for entry in rerun if entry["status"] == status)
               for status in ("unchanged", "newly_disagreeing", "newly_agreeing")}
    parameter_assumptions = [
        assumption["id"] for assumption in records.latest(root, "assumptions")
        if (assumption.get("parameter") or {}).get("component") == component["id"]
        and assumption["parameter"]["name"] == change["parameter"]
    ]
    return records.append(root, "regressions", {
        "id": proposal["id"],
        "proposal": proposal,
        "change": {"component": records.ref(component), "parameter": change["parameter"],
                   "from": current, "to": float(change["value"]), "assumptions": parameter_assumptions},
        "tests": rerun,
        "not_dependent": not_dependent,
        "summary": summary,
        "run": run_metadata(),
    })
