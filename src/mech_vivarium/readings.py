"""Readings: what the model gives for a stated quantity, worked out from the model and not written down as prose.

A record that says what the model has (a prediction, a citation's side of a comparison, a difference) goes stale the
moment the model changes, if it holds the number as a sentence. A reading holds how the number is got instead:

- from a run: ``{name, units, run, observable}`` with optional ``arm`` (``perturbed`` or ``healthy``), ``scale``, and
  ``times`` and ``over``, readings of the same kind to multiply and divide by (a ratio to the healthy arm, a specific
  activity). ``run`` names one of the record's ``runs``, written as a test's conditions are;
- from the model text: ``{name, units, component, parameter}``, the value a parameter has now.

The value found when the record was written is stored beside it. ``stale`` works every reading out again and lists
those that have moved, so that "which records does this change make wrong" is a command and not a search.
"""

import json

from mech_vivarium import composite, records, runner

ARMS = ("perturbed", "healthy")
RUN_FIELDS = {"name", "perturbation", "reference", "duration_days", "interval_days", "history_days", "history_interval_days"}
MOVED = 0.1  # a reading has moved when it differs from the stored value by more than this share of it
STORED = {"predictions": "predicted", "citations": "value", "differences": "value"}  # where each kind keeps the value it found


def parts(reading: dict, name: str) -> list[dict]:
    given = reading.get(name) or []
    return [given] if isinstance(given, dict) else list(given)


def check_shape(runs: list[dict], readings: list[dict]) -> None:
    """Raise unless the runs and readings are well formed. Says nothing about whether the model can produce them."""
    names = [run.get("name") for run in runs]
    if len(set(names)) != len(names) or not all(names):
        raise ValueError(f"runs need distinct names, got {names}")
    for run in runs:
        if set(run) - RUN_FIELDS or not {"name", "duration_days", "interval_days"} <= set(run):
            raise ValueError(f"a run is {sorted(RUN_FIELDS)} with name, duration_days and interval_days, got {sorted(run)}")
    if not readings:
        raise ValueError("at least one reading is needed")
    for reading in readings:
        if not reading.get("name") or not reading.get("units"):
            raise ValueError(f"a reading has a name and units, got {reading}")
        if "parameter" in reading:
            if not reading.get("component") or set(reading) - {"name", "units", "component", "parameter", "scale", "predicted", "value"}:
                raise ValueError(f"a reading of a parameter has name, units, component and parameter, got {sorted(reading)}")
            continue
        for part in (reading, *parts(reading, "over"), *parts(reading, "times")):
            if part.get("run") not in names or part.get("arm", "perturbed") not in ARMS or not part.get("observable"):
                raise ValueError(f"a reading names a run of the record, an arm in {ARMS} and an observable, got {part}")


def model_components(root, model_id: str) -> list[dict]:
    """The model's components as they are now, with whatever else writes what they read."""
    ids = [ref.rpartition("@v")[0] if "@v" in ref else ref for ref in records.read(root, "models", model_id)["components"]]
    return composite.with_providers(root, [records.read(root, "components", component_id) for component_id in ids])


def values(root, model_id: str, runs: list[dict], readings: list[dict], cache: dict | None = None) -> list[float]:
    """What each reading comes to under the model's components as they are now.

    ``cache`` holds the results of runs already made, by their conditions, so that many records reading the same run
    (a dose followed in a healthy person, say) cost one run between them.
    """
    cache = {} if cache is None else cache
    components = None
    results = {}
    for run in runs:
        if not any(part.get("run") == run["name"] for reading in readings for part in (reading, *parts(reading, "over"), *parts(reading, "times"))):
            continue
        key = (model_id, json.dumps({k: v for k, v in run.items() if k != "name"}, sort_keys=True))
        if key not in cache:
            components = components or model_components(root, model_id)
            cache[key] = composite.run(
                root, components, perturbation=run.get("perturbation") or [], reference=run.get("reference") or [],
                duration=float(run["duration_days"]), interval=float(run["interval_days"]), history=runner.history_of(run))
        results[run["name"]] = cache[key]

    def read(part: dict) -> float:
        arm = results[part["run"]][part.get("arm", "perturbed")]
        if part["observable"] not in arm:
            raise ValueError(f"run {part['run']} writes no {part['observable']!r}")
        return float(arm[part["observable"]])

    out = []
    for reading in readings:
        if "parameter" in reading:
            component = records.read(root, "components", reading["component"])
            value = float(composite.parameter_value(root, component, reading["parameter"]))
        else:
            value = read(reading)
            for part in parts(reading, "times"):
                value *= read(part)
            for part in parts(reading, "over"):
                value /= read(part)
        out.append(value * float(reading.get("scale", 1.0)))
    return out


def with_values(root, model_id: str, runs: list[dict], readings: list[dict], key: str = "value") -> list[dict]:
    """The readings, each with the value it has now stored under ``key``."""
    check_shape(runs, readings)
    now = values(root, model_id, runs, readings)
    return [{**{k: v for k, v in reading.items() if k != key}, key: value} for reading, value in zip(readings, now)]


def has_moved(stored: float, now: float) -> bool:
    return abs(now - stored) > MOVED * max(abs(stored), 1e-12)


def stale(root, model_id: str, kinds=("predictions", "citations", "differences")) -> list[dict]:
    """Every reading of the latest version of every record of the model, with its stored value and its value now."""
    cache, found = {}, []
    for kind in kinds:
        key = STORED[kind]
        for record in records.latest(root, kind):
            # A prediction names its model as "model"; a citation or difference, where that word is taken, as "read_from".
            if record.get("model" if kind == "predictions" else "read_from") != model_id or not record.get("readings"):
                continue
            now = values(root, model_id, record.get("runs") or [], record["readings"], cache)
            for reading, value in zip(record["readings"], now):
                found.append({"kind": kind, "record": records.ref(record), "name": reading["name"], "units": reading["units"],
                              "stored": reading[key], "now": value, "moved": has_moved(reading[key], value)})
    return found
