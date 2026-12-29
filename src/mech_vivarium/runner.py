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
    #   {kind: ratio_range, observable: ..., low: 5, high: 50, reading: ...}   (either bound may be left out)
    #   {kind: value_range, observable: ..., arm: healthy, low: 2, high: 4, reading: ...}
    could_have_disagreed: prose    # optional
    assumptions: [ids]             # beyond those the claim already carries

A protocol with more than one change is stated as periods, in place of ``duration_days`` and
``interval_days``. The settings under ``conditions`` hold throughout; a period's own are in
force during that period only:

    conditions:
      perturbation: [{component: ..., parameter: ATP7B_activity, factor: 0.05}]
      periods:
      - {days: 3650, interval_days: 10}                                  # the disease alone
      - {days: 365, interval_days: 5, perturbation: [{component: ..., parameter: k_urine, factor: 30}]}
      - {days: 90, interval_days: 5}                                     # treatment stopped
      read_at_days: 4105             # optional: from the start of the first period; by default its end
      reference_read_at_days: 3650   # optional: the first arm read at another time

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
import math
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

from mech_vivarium import composite, records

PACKAGES = ("libroadrunner", "antimony", "process-bigraph", "bigraph-schema")
DIRECTIONS = ("increased", "decreased", "unchanged")
CODE = Path(__file__).parent


_code_versions: dict[str, dict] = {}


def _head() -> str | None:
    """What HEAD points at, read from the files git keeps without starting git; None where it cannot be read that way
    (a packed reference, a linked worktree), and git is then asked each time."""
    directory = next((parent / ".git" for parent in CODE.parents if (parent / ".git").exists()), None)
    if directory is None or not directory.is_dir():
        return None
    head = (directory / "HEAD").read_text().strip()
    if not head.startswith("ref: "):
        return head
    reference = directory / head.removeprefix("ref: ")
    return reference.read_text().strip() if reference.exists() else None


def _code_version() -> dict:
    """The commit and whether the code differs from it.

    Asked of git once for each commit this process sees. It was three git calls for every record written, which was
    half the time of writing one. A process that edits its own source between records would not be noticed.
    """
    head = _head()
    if head is None or head not in _code_versions:
        def git(*args):
            return subprocess.run(["git", "-C", str(CODE), *args], check=True, capture_output=True, text=True).stdout.strip()

        top = git("rev-parse", "--show-toplevel")
        found = {
            "commit": git("rev-parse", "HEAD"),
            # uncommitted changes to code or dependencies; record files do not count
            "dirty": bool(git("status", "--porcelain", "--", f"{top}/src", f"{top}/pyproject.toml", f"{top}/uv.lock")),
        }
        if head is None:
            return found
        _code_versions[head] = found
    return dict(_code_versions[head])


def run_metadata() -> dict:
    """Timestamp and pinned code and package versions."""
    return {
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "code_version": _code_version(),
        "python": sys.version.split()[0],
        "packages": {name: version(name) for name in PACKAGES},
    }


def _factor(root, component: dict, change: dict) -> dict:
    current = composite.parameter_value(root, component, change["parameter"])
    if current == 0:
        raise ValueError(f"{change['parameter']} is 0 in {records.ref(component)}; cannot scale it to a new value")
    return {"component": component["id"], "parameter": change["parameter"], "factor": float(change["value"]) / current}


def _retarget(settings: list[dict], by_id: dict) -> list[dict]:
    """Settings aimed at a component that a change swapped out, aimed at its replacement."""
    return [{**setting, "component": by_id[setting["component"]]["id"]} if setting["component"] in by_id else setting
            for setting in settings]


def _components(root, references: list[str], perturbation: list[dict], reference: list[dict],
                changes, periods=None) -> tuple[list[dict], list, list, list, list | None]:
    """The pinned components with proposed changes applied: swaps first, then parameters.

    A change is ``{"component", "parameter", "value"}`` or ``{"replace", "with"}``.
    After a swap, settings of either arm and parameter changes that name the replaced
    component apply to its replacement, which is what it would become if accepted.
    Changes aimed at components the test does not use are ignored. The settings of ``periods`` follow a swap as
    those of the arms do.
    """
    # A test's stored run pins every component of its model, also those its observable did not depend on, and
    # those may be versions behind. A proposed change can make them matter: a swap that reads something only the
    # latest version of another component writes. What a change would give is asked of the model as it now stands,
    # which is what the test is re-run against if the change is accepted.
    components = [records.read(root, "components", reference.rpartition("@v")[0]) if changes
                  else records.read_ref(root, "components", reference) for reference in references]
    by_id = {component["id"]: component for component in components}
    for change in changes:
        if "replace" in change and change["replace"] in by_id:
            by_id[change["replace"]] = records.read(root, "components", change["with"])
    components = composite.with_providers(root, [by_id[component["id"]] for component in components])
    by_id.update({component["id"]: component for component in components if component["id"] not in by_id})
    perturbation, reference = _retarget(perturbation, by_id), _retarget(reference, by_id)
    multipliers = [_factor(root, by_id[change["component"]], change)
                   for change in changes if "parameter" in change and change["component"] in by_id]
    for multiplier, change in zip(multipliers, [c for c in changes if "parameter" in c and c["component"] in by_id]):
        multiplier["component"] = by_id[change["component"]]["id"]
    periods = periods and [{**period, **{arm: _retarget(period[arm], by_id) for arm in ("perturbation", "reference") if period.get(arm)}}
                           for period in periods]
    return components, perturbation, reference, multipliers, periods


# How close to a bound counts as on it. The solver is good to about this much, so a value
# nearer than this to a bound has not cleared it.
ON_BOUND = 1e-6


def _in_range(value: float, low: float, high: float) -> tuple[dict, bool]:
    """Whether a value is inside a range, clear of its bounds.

    A value that sits on a bound, to the solver's precision, does not agree. That case
    arises when the model shows exactly no effect and the bound is "no effect": then
    rounding alone would decide the outcome.
    """
    on_bound = any(abs(value - bound) <= ON_BOUND * max(abs(bound), 1e-12) for bound in (low, high)
                   if bound not in (float("-inf"), float("inf")))
    return ({"on_bound": True} if on_bound else {}), (low <= value <= high and not on_bound)


def _judge(comparison: dict, healthy: float, perturbed: float) -> tuple[dict, bool]:
    """Apply one comparison method; returns the extra prediction fields and whether it agrees."""
    kind = comparison.get("kind", "direction")
    if kind == "direction":
        if comparison["expected"] not in DIRECTIONS:
            raise ValueError(f"expected must be one of {DIRECTIONS}, got {comparison['expected']!r}")
        tolerance = float(comparison["tolerance"])
        if healthy == 0:
            # Something absent in the reference arm, such as scar in a healthy liver. There is no ratio, but the
            # direction is plain: anything above nothing is an increase.
            direction = "increased" if perturbed > 0 else "decreased" if perturbed < 0 else "unchanged"
        else:
            ratio = perturbed / healthy
            direction = "increased" if ratio > 1 + tolerance else "decreased" if ratio < 1 - tolerance else "unchanged"
        return {"direction": direction}, direction == comparison["expected"]
    if comparison.get("low") is None and comparison.get("high") is None:
        raise ValueError("a range needs a low bound, a high bound or both")
    # A range may be one-sided: "less than 4.8" has no low bound.
    low = float("-inf") if comparison.get("low") is None else float(comparison["low"])
    high = float("inf") if comparison.get("high") is None else float(comparison["high"])
    if low > high:
        raise ValueError(f"range low {low} is above high {high}")
    if kind == "ratio_range":
        if healthy == 0:
            raise ValueError(f"healthy {comparison['observable']} is 0; a ratio to the healthy arm is undefined")
        return _in_range(perturbed / healthy, low, high)
    if kind == "value_range":
        if comparison["arm"] not in ("healthy", "perturbed"):
            raise ValueError(f"arm must be healthy or perturbed, got {comparison['arm']!r}")
        return _in_range(healthy if comparison["arm"] == "healthy" else perturbed, low, high)
    raise ValueError(f"unknown comparison kind {kind!r}")


def history_of(conditions: dict) -> tuple[float, float] | None:
    """The past a test gives its people before the period it reads: ``(days, coupling interval)``, or None.

    ``history_days`` is run first, with every setting not marked ``after_history``. Settings so marked are applied
    when it ends, and ``duration_days`` counts from there: a labelled dose given to a patient of ten years, a
    treatment started after years of disease. The history runs at ``history_interval_days``, by default the
    largest interval of at most 30 days that divides it, however fine the period that follows.
    """
    if conditions.get("history_days") is None:
        return None
    days = float(conditions["history_days"])
    if days <= 0:
        raise ValueError(f"history_days must be positive, got {days}")
    interval = conditions.get("history_interval_days")
    return days, float(interval) if interval is not None else days / math.ceil(days / 30.0)


SINGLE_PERIOD_FIELDS = ("duration_days", "interval_days", "history_days", "history_interval_days", "reference_duration_days")


def periods_of(conditions: dict) -> tuple[list[dict], list[float]] | None:
    """The periods a test states and when each arm is read: ``(periods, [first arm, second arm])``, or None.

    Times are in days from the start of the first period. The second arm is read at ``read_at_days``, by default the
    end of the last period; the first at ``reference_read_at_days``, by default when the second is. A test stated in
    periods has no ``duration_days`` or history: the periods say all of it.
    """
    if conditions.get("periods") is None:
        if conditions.get("read_at_days") is not None or conditions.get("reference_read_at_days") is not None:
            raise ValueError("read_at_days and reference_read_at_days are for conditions stated as periods")
        return None
    mixed = [field for field in SINGLE_PERIOD_FIELDS if conditions.get(field) is not None]
    if mixed:
        raise ValueError(f"conditions stated as periods do not also have {mixed}")
    periods = conditions["periods"]
    at = conditions.get("read_at_days")
    (at,) = composite.check_periods(periods, None if at is None else [at])
    earlier = conditions.get("reference_read_at_days")
    return periods, composite.check_periods(periods, [at if earlier is None else earlier, at])


def execute(root, inputs: dict, changes=()) -> dict:
    """Prediction and outcome from stored inputs, optionally under proposed changes."""
    spec = inputs["spec"]
    comparison = spec.get("comparison")
    if comparison is None:
        return {"prediction": None, "outcome": "uninformative"}
    conditions = spec["conditions"]
    # The reference arm has its own settings, and may be read at its own time: the same person
    # earlier, or an untreated patient against a treated one.
    stated = periods_of(conditions)
    components, perturbation, reference, multipliers, periods = _components(
        root, inputs["components"], conditions.get("perturbation") or [], conditions.get("reference") or [], changes,
        stated and stated[0])
    if stated:
        first, second = composite.run(root, components, perturbation=perturbation, change=multipliers, reference=reference,
                                      periods=periods, read_at=stated[1])
        return _judged_result(comparison, first["healthy"], second["perturbed"])
    duration, interval = float(conditions["duration_days"]), float(conditions["interval_days"])
    history = history_of(conditions)
    result = composite.run(root, components, perturbation=perturbation, change=multipliers, reference=reference,
                           duration=duration, interval=interval, history=history)
    earlier = conditions.get("reference_duration_days")
    if earlier is not None and float(earlier) != duration:
        first = composite.run(root, components, perturbation=perturbation, change=multipliers, reference=reference,
                              duration=float(earlier), interval=min(interval, float(earlier) / MIN_INTERVALS), history=history)
        result = {"healthy": first["healthy"], "perturbed": result["perturbed"]}
    return _judged_result(comparison, result["healthy"], result["perturbed"])


def _judged_result(comparison: dict, first_arm: dict, second_arm: dict) -> dict:
    observable = comparison["observable"]
    healthy, perturbed = first_arm[observable], second_arm[observable]
    extra, agrees = _judge(comparison, healthy, perturbed)
    return {
        "prediction": {"observable": observable, "healthy": healthy, "perturbed": perturbed,
                       "ratio": perturbed / healthy if healthy else None, **extra},
        "outcome": "agrees" if agrees else "disagrees_unresolved",
    }


def _execute_job(job):
    root, inputs, changes, tolerate = job
    if not tolerate:
        return execute(root, inputs, changes)
    try:
        return execute(root, inputs, changes)
    except (KeyError, ValueError, RuntimeError) as problem:
        # The run names something this set of components does not have, or the solver could not integrate it.
        return {"error": f"{type(problem).__name__}: {problem}"[:300]}


def execute_many(root, jobs: list[tuple[dict, tuple]], tolerate: bool = False, workers: int | None = None) -> list[dict]:
    """``execute`` for each ``(inputs, changes)``, in order, across the machine's cores.

    Runs are independent and only read the library, so they are done in parallel. Each worker
    process loads the simulation libraries once. A handful of runs is done in this process.
    With ``tolerate``, a run that cannot be set up gives ``{"error": ...}`` in its place; that is
    for trying stored tests against a component they were not written for.
    """
    if len(jobs) < 8:
        return [_execute_job((root, inputs, changes, tolerate)) for inputs, changes in jobs]
    import concurrent.futures
    import multiprocessing
    import os
    workers = workers or max(1, min(len(jobs) // 4, (os.cpu_count() or 2) - 2))
    with concurrent.futures.ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn")) as pool:
        return list(pool.map(_execute_job, [(str(root), inputs, changes, tolerate) for inputs, changes in jobs], chunksize=8))


METHODS = {
    "direction": "Ratio of the perturbed arm to the healthy arm at the end of the run. Beyond "
                 "1 +/- tolerance is increased or decreased; within it is unchanged.",
    "ratio_range": "Ratio of the perturbed arm to the healthy arm at the end of the run, against a range. "
                   "A value sitting on a bound, to the solver's precision, has not cleared it.",
    "value_range": "Value of one arm at the end of the run, in the component's units, against a range. "
                   "A value sitting on a bound, to the solver's precision, has not cleared it.",
}


def _method(comparison: dict) -> dict:
    kind = comparison.get("kind", "direction")
    fields = {"direction": ("tolerance",), "ratio_range": ("low", "high"), "value_range": ("arm", "low", "high")}[kind]
    return {"kind": "direction_vs_healthy_arm" if kind == "direction" else kind,
            **{field: comparison.get(field) for field in fields}, "description": METHODS[kind]}


def _expected(comparison: dict):
    if comparison.get("kind", "direction") == "direction":
        return comparison["expected"]
    return {"low": comparison.get("low"), "high": comparison.get("high")}


def _setting_key(setting: dict) -> list:
    late = ["after_history"] if setting.get("after_history") else []  # left out when not, so older tests keep their identity
    if setting.get("value") is not None:
        return [setting["component"], setting["parameter"], "=", float(setting["value"]), *late]
    return [setting["component"], setting["parameter"], float(setting["factor"]), *late]


def _in_order(settings: list[dict]) -> list[list]:
    """The keys of an arm's settings in a fixed order.

    One parameter may be both set and multiplied in one arm, as when it is held at a value through the history and
    scaled after it. The two keys then differ where one has "=" and the other a number, which do not compare, so
    text is put before numbers. Keys that compared before are in the order they had.
    """
    keys = [_setting_key(setting) for setting in settings]
    return sorted(keys, key=lambda key: [(0, part, 0.0) if isinstance(part, str) else (1, "", part) for part in key])


def identity(claim_id: str, spec: dict) -> str:
    """What makes two tests the same test: everything that determines the result.

    The claim, the components, what was simulated and how it was compared. The prose
    (mapping, reading) and the assumptions named do not change what the model gives, so
    two specs that differ only there are one deterministic test, not two. Numbers are
    compared as numbers, so 3650 and 3650.0 are the same duration.
    """
    def number(value):
        return None if value is None else float(value)

    conditions, comparison = spec.get("conditions") or {}, spec.get("comparison") or {}
    return json.dumps({
        "claim": claim_id,
        "model": sorted(spec["model"]),
        "perturbation": _in_order(conditions.get("perturbation") or []),
        # Left out when there is none, so tests written before arms could differ keep their identity.
        **({"reference": _in_order(conditions["reference"])} if conditions.get("reference") else {}),
        **({"reference_duration": number(conditions["reference_duration_days"])}
           if conditions.get("reference_duration_days") is not None else {}),
        "duration": number(conditions.get("duration_days")),
        "interval": number(conditions.get("interval_days")),
        **({"history": [number(value) for value in history_of(conditions)]} if conditions.get("history_days") is not None else {}),
        # Left out when there are none, so tests of one period keep their identity.
        **({"periods": [[number(period["days"]), number(period["interval_days"]), _in_order(period.get("perturbation") or []),
                         _in_order(period.get("reference") or [])] for period in conditions["periods"]],
            "read_at": periods_of(conditions)[1]} if conditions.get("periods") is not None else {}),
        "comparison": [comparison.get("kind", "direction") if comparison else None, comparison.get("observable"),
                       comparison.get("expected"), number(comparison.get("low")), number(comparison.get("high")),
                       comparison.get("arm"), number(comparison.get("tolerance"))],
    }, sort_keys=True)


def identity_of(test: dict) -> str:
    return identity(test["compares"]["claim"].rpartition("@v")[0], test["run"]["inputs"]["spec"])


_identities: dict[str, dict[str, str]] = {}  # library path -> {test identity: test id}


def test_id(root, claim: dict, spec: dict) -> str:
    """The id of the stored test with this identity, or a new id if there is none.

    Reading every stored test to find one is what made recording a test slow, so the identities
    are indexed once per process and added to as tests are written. A hit is checked against the
    stored record, because a test can be retired after it was indexed.
    """
    key = identity(claim["id"], spec)
    index = _identities.get(str(Path(root).resolve()))
    if index is None:
        index = _identities[str(Path(root).resolve())] = {identity_of(test): test["id"] for test in records.latest(root, "tests")}
    found = index.get(key)
    if found:
        stored = records.read(root, "tests", found)
        if "duplicate_of" not in stored and "replaced_by" not in stored and "superseded_by" not in claim:
            return found
    index[key] = f"test-{hashlib.sha1(key.encode()).hexdigest()[:10]}"
    return index[key]


def inputs_for(root, spec: dict, memo: dict | None = None) -> tuple[list[dict], dict]:
    """The components a spec runs against, and the inputs that pin the run.

    ``memo`` is a dict a caller may share across many specs while the library does not change:
    specs that name the same components resolve to the same model.
    """
    # The model is what the spec names, plus whatever those components read from.
    key = tuple(spec["model"])
    if memo is None or key not in memo:
        components = composite.with_providers(root, [records.read(root, "components", cid) for cid in spec["model"]])
        if memo is not None:
            memo[key] = components
    else:
        components = memo[key]
    claim_version = records.versions(root, "claims", spec["claim"])[-1]
    return components, {"spec": spec, "claim": f"{spec['claim']}@v{claim_version}", "components": [records.ref(c) for c in components]}


def run_test(root, spec: dict, result: dict | None = None) -> dict:
    """Run a spec and append the result as a test record. ``result`` is the outcome of
    ``execute`` on this spec's inputs if it was already computed, as when many are run at once."""
    unknown = spec.keys() - {"claim", "model", "conditions", "mapping", "comparison", "uninformative_because",
                             "could_have_disagreed", "assumptions", "source_details"}
    if unknown:
        raise ValueError(f"unknown spec fields {sorted(unknown)}")
    if ("comparison" in spec) == ("uninformative_because" in spec):
        raise ValueError("a spec needs exactly one of comparison or uninformative_because")

    claim = records.read(root, "claims", spec["claim"])
    components, inputs = inputs_for(root, spec)
    comparison = spec.get("comparison")
    stated = periods_of(spec.get("conditions") or {})
    if stated and comparison and len(composite.depends_on(components, comparison["observable"])) > 1:
        # Nothing refines the intervals of a test in periods afterwards (see refine_coupling), so it is held to the
        # minimum when it is written. Counted up to the later of the two readings.
        periods, times = stated
        steps, start = 0.0, 0.0
        for period in periods:
            steps += max(0.0, min(float(period["days"]), max(times) - start)) / float(period["interval_days"])
            start += float(period["days"])
        if steps < MIN_INTERVALS - composite.SLACK:
            raise ValueError(f"{comparison['observable']} depends on more than one component and the periods give {steps:g} coupling "
                             f"intervals before it is read; at least {MIN_INTERVALS} are needed for an effect to cross between components")
    result = result or execute(root, inputs)

    record = {
        "id": test_id(root, claim, spec),
        "compares": {"claim": records.ref(claim), "model": inputs["components"]},
        "context": {
            "conditions": spec.get("conditions"),
            "source_context": claim["context"],
            "mapping": spec["mapping"],
            # Lines from the paper's full text stating the conditions of what it measured, if they were read.
            **({"source_details": spec["source_details"]} if spec.get("source_details") else {}),
            # A component written with this claim in view cannot be independently tested by it.
            **({"informed_the_model": informed} if (informed := [
                records.ref(c) for c in components if claim["id"] in [r.rpartition("@v")[0] for r in c.get("written_for") or []]
            ]) else {}),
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


# A run needs at least this many coupling intervals for an effect to cross between components.
MIN_INTERVALS = 40


def coarsely_coupled(root) -> list[dict]:
    """Live tests whose observable depends on more than one component but whose run had too few
    coupling intervals for an effect to cross between them."""
    found = []
    for test in records.latest(root, "tests"):
        conditions = test["context"]["conditions"]
        # A test stated in periods is held to the minimum when it is written; see run_test.
        if not test["prediction"] or len(test["run"]["depends_on"]) < 2 or conditions.get("periods") is not None:
            continue
        if float(conditions["duration_days"]) / float(conditions["interval_days"]) < MIN_INTERVALS:
            found.append(test)
    return found


def refine_coupling(root) -> list[dict]:
    """Re-run coarsely coupled tests with a finer interval; the coarse run is kept as history.

    Returns what changed. A resolution that named the old test is extended to the new one.
    """
    changed = []
    for test in coarsely_coupled(root):
        spec = json.loads(json.dumps(test["run"]["inputs"]["spec"]))
        duration = float(spec["conditions"]["duration_days"])
        spec["conditions"]["interval_days"] = min(30.0, duration / MIN_INTERVALS)
        new = run_test(root, spec)
        records.append(root, "tests", {**records.read(root, "tests", test["id"]), "replaced_by": [records.ref(new)]})
        for resolution in records.latest(root, "resolutions"):
            if any(reference.rpartition("@v")[0] == test["id"] for reference in resolution["tests"]) \
                    and records.ref(new) not in resolution["tests"] and new["outcome"] == "disagrees_unresolved":
                records.append(root, "resolutions", {**resolution, "tests": [*resolution["tests"], records.ref(new)]})
        changed.append({"from": records.ref(test), "to": records.ref(new), "outcome_before": test["outcome"],
                        "outcome_after": new["outcome"],
                        "value_before": test["prediction"]["perturbed"], "value_after": new["prediction"]["perturbed"]})
    return changed


def fold_duplicates(root) -> list[dict]:
    """Fold stored tests that are the same deterministic test into one.

    The first of each group is kept and re-run once naming the assumptions of all of
    them, so no assumption loses the coverage it had. The others get a version marked
    ``duplicate_of`` and drop out of every current view. A resolution that named a
    folded test is extended to the one that was kept.
    """
    groups: dict[str, list[dict]] = {}
    for test in records.latest(root, "tests"):
        groups.setdefault(identity_of(test), []).append(test)
    folded = []
    for tests in groups.values():
        if len(tests) < 2:
            continue
        keep, *others = sorted(tests, key=lambda test: test["id"])
        claim = records.read_ref(root, "claims", keep["compares"]["claim"])
        named = sorted({a for test in tests for a in test["assumptions"]} - set(claim["assumptions"]))
        spec = {**keep["run"]["inputs"]["spec"], **({"assumptions": named} if keep["prediction"] else {})}
        kept = run_test(root, spec)
        for other in others:
            records.append(root, "tests", {**other, "duplicate_of": records.ref(kept)})
        gone = {other["id"] for other in others}
        for resolution in records.latest(root, "resolutions"):
            if any(reference.rpartition("@v")[0] in gone for reference in resolution["tests"]) \
                    and records.ref(kept) not in resolution["tests"]:
                records.append(root, "resolutions", {**resolution, "tests": [*resolution["tests"], records.ref(kept)]})
        folded.append({"kept": records.ref(kept), "folded": [records.ref(other) for other in others]})
    return folded
