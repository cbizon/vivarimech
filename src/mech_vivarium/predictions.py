"""Predictions: what the model says about something nobody has compared it with yet.

A claim comes from a paper and a test compares the model with it. A prediction runs the other way: it is a statement
the model makes, with the runs that produce it, kept until someone measures it. Each prediction holds

- ``runs``: named conditions, written as a test's conditions are (settings, duration, interval, history);
- ``readings``: what is read from those runs, each with the value the model gave when the prediction was written. A
  reading is one observable of one arm of one run, times ``scale``, times any readings listed in ``times`` and divided by
  any listed in ``over``: a ratio to the healthy arm, or the specific activity of one pool against another;
- ``kind``: ``assumption`` when it follows from something assumed in order to fit data, so that testing it tests the
  assumption (named in ``rests_on``), or ``perturbation`` when it is the model as it stands under a setting no test covers;
- ``standing``: whether the literature has already measured it, and ``test``: the study that would settle it.

The stored values are what the model said then. ``current`` works them out again under the components as they are now,
so a prediction that a later change to the model has moved can be found.
"""

import datetime

from mech_vivarium import composite, records, runner

KINDS = ("assumption", "perturbation")
# unchecked: nobody has looked in the literature yet. open: looked for, and nobody has measured it.
# proposed: others have suggested it in print, nobody has measured it.
# partly_known: the direction is known, the size or the specific comparison is not.
# known: measured, and it agrees. contradicted: measured, and it does not.
STANDINGS = ("unchecked", "open", "proposed", "partly_known", "known", "contradicted")
ARMS = ("perturbed", "healthy")
RUN_FIELDS = {"name", "perturbation", "reference", "duration_days", "interval_days", "history_days", "history_interval_days"}
MOVED = 0.1  # a reading has moved when it differs from the stored value by more than this share of it


def _components(root, model_id: str) -> list[dict]:
    """The model's components as they are now, with whatever else writes what they read."""
    ids = [ref.rpartition("@v")[0] if "@v" in ref else ref for ref in records.read(root, "models", model_id)["components"]]
    return composite.with_providers(root, [records.read(root, "components", component_id) for component_id in ids])


def _check_shape(prediction: dict) -> None:
    if prediction["kind"] not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}, got {prediction['kind']!r}")
    if prediction["standing"] not in STANDINGS:
        raise ValueError(f"standing must be one of {STANDINGS}, got {prediction['standing']!r}")
    if prediction["kind"] == "assumption" and not prediction["rests_on"]:
        raise ValueError("a prediction of kind assumption names what it rests on")
    names = [run["name"] for run in prediction["runs"]]
    if not names or len(set(names)) != len(names):
        raise ValueError(f"runs need distinct names, got {names}")
    for run in prediction["runs"]:
        if set(run) - RUN_FIELDS or not {"name", "duration_days", "interval_days"} <= set(run):
            raise ValueError(f"a run is {sorted(RUN_FIELDS)} with name, duration_days and interval_days, got {sorted(run)}")
    if not prediction["readings"]:
        raise ValueError("a prediction reads at least one thing")
    for reading in prediction["readings"]:
        for part in (reading, *_parts(reading, "over"), *_parts(reading, "times")):
            if part.get("run") not in names or part.get("arm", "perturbed") not in ARMS or not part.get("observable"):
                raise ValueError(f"a reading names a run of the prediction, an arm in {ARMS} and an observable, got {part}")
        if not reading.get("name") or not reading.get("units"):
            raise ValueError(f"a reading has a name and units, got {reading}")


def _parts(reading: dict, name: str) -> list[dict]:
    given = reading.get(name) or []
    return [given] if isinstance(given, dict) else list(given)


def values(root, model_id: str, runs: list[dict], readings: list[dict]) -> list[float]:
    """What each reading comes to under the model's components as they are now."""
    components = _components(root, model_id)
    results = {}
    for run in runs:
        results[run["name"]] = composite.run(
            root, components, perturbation=run.get("perturbation") or [], reference=run.get("reference") or [],
            duration=float(run["duration_days"]), interval=float(run["interval_days"]), history=runner.history_of(run))

    def read(part: dict) -> float:
        arm = results[part["run"]][part.get("arm", "perturbed")]
        if part["observable"] not in arm:
            raise ValueError(f"run {part['run']} writes no {part['observable']!r}")
        return float(arm[part["observable"]])

    out = []
    for reading in readings:
        value = read(reading) * float(reading.get("scale", 1.0))
        for part in _parts(reading, "times"):
            value *= read(part)
        for part in _parts(reading, "over"):
            value /= read(part)
        out.append(value)
    return out


def record(root, model_id: str, prediction: dict, author: str) -> dict:
    """Write a prediction, with the value of each reading worked out now. The same id again writes the next version."""
    given = {"id", "statement", "kind", "runs", "readings", "standing", "rests_on", "test"}
    allowed = given | {"literature", "citations", "explanation", "note"}
    if set(prediction) - allowed or not given <= set(prediction):
        raise ValueError(f"a prediction has {sorted(given)} and may have {sorted(allowed - given)}; "
                         f"missing {sorted(given - set(prediction))}, unknown {sorted(set(prediction) - allowed)}")
    _check_shape(prediction)
    for ref in prediction["rests_on"]:
        kind, _, record_id = ref.partition("/")
        records.read(root, kind, record_id)  # raises if it names nothing
    for ref in prediction.get("citations") or []:
        records.read_ref(root, "citations", ref)
    now = values(root, model_id, prediction["runs"], prediction["readings"])
    readings = [{**{k: v for k, v in reading.items() if k != "predicted"}, "predicted": value}
                for reading, value in zip(prediction["readings"], now)]
    return records.append(root, "predictions", {
        **prediction, "readings": readings, "model": model_id, "written_by": author,
        "created": datetime.date.today().isoformat()})


def current(root, prediction: dict) -> list[dict]:
    """Each reading with its stored value, its value now, and whether it has moved."""
    now = values(root, prediction["model"], prediction["runs"], prediction["readings"])
    out = []
    for reading, value in zip(prediction["readings"], now):
        stored = reading["predicted"]
        out.append({"name": reading["name"], "units": reading["units"], "predicted": stored, "now": value,
                    "moved": abs(value - stored) > MOVED * max(abs(stored), 1e-12)})
    return out
