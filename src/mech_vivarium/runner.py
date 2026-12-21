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


def execute(root, inputs: dict, change=()) -> dict:
    """Prediction and outcome from stored inputs, optionally under a proposed change."""
    spec = inputs["spec"]
    comparison = spec.get("comparison")
    if comparison is None:
        return {"prediction": None, "outcome": "uninformative"}
    if comparison["expected"] not in DIRECTIONS:
        raise ValueError(f"expected must be one of {DIRECTIONS}, got {comparison['expected']!r}")
    components = [records.read_ref(root, "components", reference) for reference in inputs["components"]]
    conditions = spec["conditions"]
    result = composite.run(
        root,
        components,
        perturbation=conditions.get("perturbation") or [],
        change=change,
        duration=float(conditions["duration_days"]),
        interval=float(conditions["interval_days"]),
    )
    observable = comparison["observable"]
    healthy, perturbed = result["healthy"][observable], result["perturbed"][observable]
    if healthy == 0:
        raise ValueError(f"healthy {observable} is 0; a ratio to the healthy arm is undefined")
    ratio = perturbed / healthy
    tolerance = float(comparison["tolerance"])
    direction = "increased" if ratio > 1 + tolerance else "decreased" if ratio < 1 - tolerance else "unchanged"
    return {
        "prediction": {"observable": observable, "healthy": healthy, "perturbed": perturbed,
                       "ratio": ratio, "direction": direction},
        "outcome": "agrees" if direction == comparison["expected"] else "disagrees_unresolved",
    }


def test_id(claim: dict, spec: dict) -> str:
    """One id per comparison: the same claim, model and conditions are the same test."""
    identity = {
        "claim": claim["id"],
        "model": spec["model"],
        "conditions": spec.get("conditions"),
        "comparison": {key: (spec.get("comparison") or {}).get(key) for key in ("observable", "expected")},
    }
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
            "supports": claim["supports"],
            "expected": comparison["expected"] if comparison else None,
            "reading": comparison["reading"] if comparison else None,
        },
        "method": (
            {"kind": "direction_vs_healthy_arm", "tolerance": comparison["tolerance"],
             "description": "Ratio of the perturbed arm to the healthy arm at the end of the run. Beyond "
                            "1 +/- tolerance is increased or decreased; within it is unchanged."}
            if comparison else None
        ),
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
