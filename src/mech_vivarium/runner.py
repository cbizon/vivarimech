"""Run one test: a claim against the model, in a stated context.

A test spec is the context. It says which claim, which components, what was
simulated, how the source's context was mapped onto the simulation, and how the
claim was read as something the model can be compared to:

    claim: claim-dismech-...
    model: [copper-intestinal-absorption, copper-hepatic-systemic]
    conditions:
      perturbation: [{component: ..., parameter: ATP7B_activity, factor: 0.05}]
      duration_days: 3650
      interval_days: 30
    mapping: prose
    comparison:
      observable: Cu_plasma_Cp
      expected: decreased          # increased | decreased | unchanged, perturbed vs healthy arm
      tolerance: 0.1
      reading: prose
    # or a range, for a claim that gives numbers:
    #   {kind: ratio_range, observable: ..., low: 5, high: 50, reading: ...}
    #   {kind: value_range, observable: ..., arm: healthy, low: 2, high: 4, reading: ...}
    could_have_disagreed: prose    # optional
    assumptions: [ids]             # beyond those the claim already carries

A spec with ``uninformative_because`` instead of ``comparison`` records that the
claim was examined and cannot test the model.

The spec and the pinned component versions are stored in the test record under
``run.inputs``. ``execute`` runs from those inputs alone, so a stored test can be
replayed, or re-run against a proposed change.

Outcomes written here are ``agrees``, ``disagrees_unresolved`` and
``uninformative``. The other outcomes in the design (constrains, changes the model,
disagrees with an explaining assumption) are decisions about what to do with a
disagreement. They are made by whoever resolves it, not by the runner.
"""

import datetime
import hashlib
import json
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from mech_vivarium import composite, records

PACKAGES = ("libroadrunner", "antimony", "process-bigraph", "bigraph-schema")
DIRECTIONS = ("increased", "decreased", "unchanged")
CODE = Path(__file__).parent


def run_metadata() -> dict:
    """Timestamp and pinned code and package versions."""
    def git(*args):
        return subprocess.run(["git", "-C", str(CODE), *args], check=True, capture_output=True, text=True).stdout.strip()

    top = git("rev-parse", "--show-toplevel")
    return {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "code_version": {
            "commit": git("rev-parse", "HEAD"),
            # uncommitted changes to code or dependencies; record files do not count
            "dirty": bool(git("status", "--porcelain", "--", f"{top}/src", f"{top}/pyproject.toml", f"{top}/uv.lock")),
        },
        "python": sys.version.split()[0],
        "packages": {name: version(name) for name in PACKAGES},
    }


def _factor(root, component: dict, change: dict) -> dict:
    current = composite.parameter_value(root, component, change["parameter"])
    if current == 0:
        raise ValueError(f"{change['parameter']} is 0 in {records.ref(component)}; cannot scale it to a new value")
    return {"component": component["id"], "parameter": change["parameter"], "factor": float(change["value"]) / current}


def _components(root, references: list[str], perturbation: list[dict], changes) -> tuple[list[dict], list, list]:
    """The pinned components with proposed changes applied: swaps first, then parameters.

    A change is ``{"component", "parameter", "value"}`` or ``{"replace", "with"}``.
    After a swap, perturbations and parameter changes that name the replaced
    component apply to its replacement, which is what it would become if accepted.
    Changes aimed at components the test does not use are ignored.
    """
    components = [records.read_ref(root, "components", reference) for reference in references]
    by_id = {component["id"]: component for component in components}
    for change in changes:
        if "replace" in change and change["replace"] in by_id:
            by_id[change["replace"]] = records.read(root, "components", change["with"])
    components = [by_id[component["id"]] for component in components]
    perturbation = [{**multiplier, "component": by_id[multiplier["component"]]["id"]}
                    if multiplier["component"] in by_id else multiplier for multiplier in perturbation]
    multipliers = [_factor(root, by_id[change["component"]], change)
                   for change in changes if "parameter" in change and change["component"] in by_id]
    for multiplier, change in zip(multipliers, [c for c in changes if "parameter" in c and c["component"] in by_id]):
        multiplier["component"] = by_id[change["component"]]["id"]
    return components, perturbation, multipliers


def _judge(comparison: dict, healthy: float, perturbed: float) -> tuple[dict, bool]:
    """Apply one comparison method; returns the extra prediction fields and whether it agrees."""
    kind = comparison.get("kind", "direction")
    if kind == "direction":
        if comparison["expected"] not in DIRECTIONS:
            raise ValueError(f"expected must be one of {DIRECTIONS}, got {comparison['expected']!r}")
        if healthy == 0:
            raise ValueError(f"healthy {comparison['observable']} is 0; a ratio to the healthy arm is undefined")
        tolerance = float(comparison["tolerance"])
        ratio = perturbed / healthy
        direction = "increased" if ratio > 1 + tolerance else "decreased" if ratio < 1 - tolerance else "unchanged"
        return {"direction": direction}, direction == comparison["expected"]
    low, high = float(comparison["low"]), float(comparison["high"])
    if low > high:
        raise ValueError(f"range low {low} is above high {high}")
    if kind == "ratio_range":
        if healthy == 0:
            raise ValueError(f"healthy {comparison['observable']} is 0; a ratio to the healthy arm is undefined")
        return {}, low <= perturbed / healthy <= high
    if kind == "value_range":
        if comparison["arm"] not in ("healthy", "perturbed"):
            raise ValueError(f"arm must be healthy or perturbed, got {comparison['arm']!r}")
        return {}, low <= (healthy if comparison["arm"] == "healthy" else perturbed) <= high
    raise ValueError(f"unknown comparison kind {kind!r}")


def execute(root, inputs: dict, changes=()) -> dict:
    """Prediction and outcome from stored inputs, optionally under proposed changes."""
    spec = inputs["spec"]
    comparison = spec.get("comparison")
    if comparison is None:
        return {"prediction": None, "outcome": "uninformative"}
    conditions = spec["conditions"]
    components, perturbation, multipliers = _components(
        root, inputs["components"], conditions.get("perturbation") or [], changes)
    result = composite.run(
        root,
        components,
        perturbation=perturbation,
        change=multipliers,
        duration=float(conditions["duration_days"]),
        interval=float(conditions["interval_days"]),
    )
    observable = comparison["observable"]
    healthy, perturbed = result["healthy"][observable], result["perturbed"][observable]
    extra, agrees = _judge(comparison, healthy, perturbed)
    return {
        "prediction": {"observable": observable, "healthy": healthy, "perturbed": perturbed,
                       "ratio": perturbed / healthy if healthy else None, **extra},
        "outcome": "agrees" if agrees else "disagrees_unresolved",
    }


METHODS = {
    "direction": "Ratio of the perturbed arm to the healthy arm at the end of the run. Beyond "
                 "1 +/- tolerance is increased or decreased; within it is unchanged.",
    "ratio_range": "Ratio of the perturbed arm to the healthy arm at the end of the run, against a range.",
    "value_range": "Value of one arm at the end of the run, in the component's units, against a range.",
}


def _method(comparison: dict) -> dict:
    kind = comparison.get("kind", "direction")
    fields = {"direction": ("tolerance",), "ratio_range": ("low", "high"), "value_range": ("arm", "low", "high")}[kind]
    return {"kind": "direction_vs_healthy_arm" if kind == "direction" else kind,
            **{field: comparison[field] for field in fields}, "description": METHODS[kind]}


def _expected(comparison: dict):
    if comparison.get("kind", "direction") == "direction":
        return comparison["expected"]
    return {"low": comparison["low"], "high": comparison["high"]}


def test_id(claim: dict, spec: dict) -> str:
    """One id per comparison: the same claim, model and conditions are the same test."""
    identity = {
        "claim": claim["id"],
        "model": spec["model"],
        "conditions": spec.get("conditions"),
        "comparison": {key: (spec.get("comparison") or {}).get(key) for key in ("observable", "expected")},
    }
    comparison = spec.get("comparison") or {}
    if comparison.get("kind", "direction") != "direction":
        identity["comparison"] = {key: comparison.get(key) for key in ("kind", "observable", "arm", "low", "high")}
    digest = hashlib.sha1(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:10]
    return f"test-{digest}"


def run_test(root, spec: dict) -> dict:
    """Run a spec and append the result as a test record."""
    unknown = spec.keys() - {"claim", "model", "conditions", "mapping", "comparison", "uninformative_because",
                             "could_have_disagreed", "assumptions"}
    if unknown:
        raise ValueError(f"unknown spec fields {sorted(unknown)}")
    if ("comparison" in spec) == ("uninformative_because" in spec):
        raise ValueError("a spec needs exactly one of comparison or uninformative_because")

    claim = records.read(root, "claims", spec["claim"])
    components = [records.read(root, "components", component_id) for component_id in spec["model"]]
    comparison = spec.get("comparison")
    inputs = {"spec": spec, "claim": records.ref(claim), "components": [records.ref(c) for c in components]}
    result = execute(root, inputs)

    record = {
        "id": test_id(claim, spec),
        "compares": {"claim": records.ref(claim), "model": inputs["components"]},
        "context": {
            "conditions": spec.get("conditions"),
            "source_context": claim["context"],
            "mapping": spec["mapping"],
        },
        "prediction": result["prediction"],
        "observed": {
            "statement": claim["statement"],
            "supports": claim.get("supports"),
            **({"passage": records.read_ref(root, "passages", claim["passage"])["text"], "span": claim.get("span")}
               if claim.get("passage") else {}),
            "expected": _expected(comparison) if comparison else None,
            "reading": comparison["reading"] if comparison else None,
        },
        "method": _method(comparison) if comparison else None,
        "outcome": result["outcome"],
        "assumptions": sorted({*claim["assumptions"], *(spec.get("assumptions") or [])}),
        "run": {
            **run_metadata(),
            "depends_on": composite.depends_on(components, comparison["observable"]) if comparison else [],
            "inputs": inputs,
        },
    }
    if "could_have_disagreed" in spec:
        record["could_have_disagreed"] = spec["could_have_disagreed"]
    if "uninformative_because" in spec:
        record["uninformative_because"] = spec["uninformative_because"]
    for assumption_id in record["assumptions"]:
        records.read(root, "assumptions", assumption_id)  # fail if a named assumption does not exist
    return records.append(root, "tests", record)


def replay(root, test: dict) -> dict:
    """Re-run a stored test from its stored inputs; says whether it reproduces."""
    result = execute(root, test["run"]["inputs"])
    return {**result, "reproduces": result["outcome"] == test["outcome"]}
