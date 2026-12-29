"""Readings: what the model gives for a stated quantity, worked out from the model and not written down as prose.

A record that says what the model has (a prediction, a citation's side of a comparison, a difference) goes stale the
moment the model changes, if it holds the number as a sentence. A reading holds how the number is got instead:

- from a run: ``{name, units, run, observable}`` with optional ``arm`` (``perturbed`` or ``healthy``), ``scale``, and
  ``times`` and ``over``, readings of the same kind to multiply and divide by (a ratio to the healthy arm, a specific
  activity). ``run`` names one of the record's ``runs``, written as a test's conditions are;
- from the model text: ``{name, units, component, parameter}``, the value a parameter has now.

A reading may also carry ``measured``: the number from the source that it is set against.

The value found when the record was written is stored beside it. ``stale`` works every reading out again and lists
those that have moved, so that "which records does this change make wrong" is a command and not a search.

A record's sentences about the model can be written as templates over its readings, so that they are worked out
too: ``templates`` maps a field to text in which ``{v[0]:.3g}`` is the first reading's value, ``{m[0]}`` what it was
measured as and ``{r[0]:.2f}`` the ratio of the two. ``restate`` then writes the next version of every record whose
readings moved, with the values and the templated sentences brought up to date. A record with readings and no
templates cannot be restated that way: it is reported, for a person.
"""

import datetime
import json

from mech_vivarium import composite, records, runner

ARMS = ("perturbed", "healthy")
RUN_FIELDS = {"name", "perturbation", "reference", "duration_days", "interval_days", "history_days", "history_interval_days", "periods"}
MOVED = 0.02  # a reading has moved when it differs from the stored value by more than this share of it
WITHIN = 0.3  # a model value supports a measured one when their ratio is within this of 1; see the relations in literature.py
STORED = {"predictions": "predicted", "citations": "value", "differences": "value"}  # where each kind keeps the value it found
TEMPLATED = {"citations": ("model_value", "comparable"), "differences": ("model", "size")}  # the fields that may be written as templates


def parts(reading: dict, name: str) -> list[dict]:
    given = reading.get(name) or []
    return [given] if isinstance(given, dict) else list(given)


def check_shape(runs: list[dict], readings: list[dict]) -> None:
    """Raise unless the runs and readings are well formed. Says nothing about whether the model can produce them."""
    names = [run.get("name") for run in runs]
    if len(set(names)) != len(names) or not all(names):
        raise ValueError(f"runs need distinct names, got {names}")
    for run in runs:
        # One period, with or without a history, or a list of periods (composite.run); never both.
        if set(run) - RUN_FIELDS or ("periods" in run) == bool({"duration_days", "interval_days"} & set(run)) \
                or ("periods" not in run and not {"duration_days", "interval_days"} <= set(run)) \
                or ("periods" in run and {"history_days", "history_interval_days"} & set(run)):
            raise ValueError(f"a run is {sorted(RUN_FIELDS)} with name and either duration_days and interval_days or periods, got {sorted(run)}")
        if "periods" in run:
            composite.check_periods(run["periods"])
    if not readings:
        raise ValueError("at least one reading is needed")
    for reading in readings:
        if not reading.get("name") or not reading.get("units"):
            raise ValueError(f"a reading has a name and units, got {reading}")
        if "parameter" in reading:
            if not reading.get("component") or set(reading) - {"name", "units", "component", "parameter", "scale", "predicted", "value", "measured"}:
                raise ValueError(f"a reading of a parameter has name, units, component and parameter, got {sorted(reading)}")
            continue
        for part in (reading, *parts(reading, "over"), *parts(reading, "times")):
            if part.get("run") not in names or part.get("arm", "perturbed") not in ARMS or not part.get("observable"):
                raise ValueError(f"a reading names a run of the record, an arm in {ARMS} and an observable, got {part}")
            if part.get("at_days") is not None:
                # When in the run it is read, in days from the start of the first period; by default the run's end.
                run = runs[names.index(part["run"])]
                if "periods" not in run:
                    raise ValueError(f"at_days is for a run stated as periods, and {part['run']!r} is not; got {part}")
                composite.check_periods(run["periods"], [part["at_days"]])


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
        reading_it = [part for reading in readings for part in (reading, *parts(reading, "over"), *parts(reading, "times"))
                      if part.get("run") == run["name"]]
        if not reading_it:
            continue
        # A run in periods is made once and read at every time its readings ask for; None stands for its end.
        end = sum(float(period["days"]) for period in run["periods"]) if "periods" in run else None
        times = sorted({float(part["at_days"]) if part.get("at_days") is not None else end for part in reading_it}) if "periods" in run else []
        key = (model_id, json.dumps([{k: v for k, v in run.items() if k != "name"}, times], sort_keys=True))
        if key not in cache:
            components = components or model_components(root, model_id)
            settings = {"perturbation": run.get("perturbation") or [], "reference": run.get("reference") or []}
            if "periods" in run:
                cache[key] = dict(zip(times, composite.run(root, components, **settings, periods=run["periods"], read_at=times)))
                cache[key][None] = cache[key][end]
            else:
                cache[key] = {None: composite.run(root, components, **settings, duration=float(run["duration_days"]),
                                                  interval=float(run["interval_days"]), history=runner.history_of(run))}
        results[run["name"]] = cache[key]

    def read(part: dict) -> float:
        arm = results[part["run"]][None if part.get("at_days") is None else float(part["at_days"])][part.get("arm", "perturbed")]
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


def render(templates: dict, readings: list[dict], key: str = "value") -> dict:
    """The templated fields as sentences, from the readings' values."""
    v = [reading[key] for reading in readings]
    m = [reading.get("measured") for reading in readings]
    r = [value / measured if measured else None for value, measured in zip(v, m)]
    try:
        sentences = {field: text.format(v=v, m=m, r=r) for field, text in templates.items()}
    except (IndexError, KeyError, TypeError, ValueError) as problem:
        raise ValueError(f"a template does not fit its readings: {problem}") from None
    for field, text in sentences.items():
        if "None" in text and "None" not in templates[field]:
            raise ValueError(f"a template does not fit its readings: {field} uses what a reading was measured as, and that reading has no 'measured'")
    return sentences


def restate(root, model_id: str) -> dict:
    """Bring citations and differences up to date with the model: the next version of each whose readings moved.

    Returns the records written, and those that moved but hold their sentences as plain text, which a person has to
    restate. Predictions are not touched: what one predicts is its statement, and a moved reading there is news.
    """
    cache, written, by_hand = {}, [], []
    for kind in ("citations", "differences"):
        for record in records.latest(root, kind):
            if record.get("read_from") != model_id or not record.get("readings"):
                continue
            now = values(root, model_id, record.get("runs") or [], record["readings"], cache)
            moved = [has_moved(reading["value"], value) for reading, value in zip(record["readings"], now)]
            fresh = [{**reading, "value": value} for reading, value in zip(record["readings"], now)]
            templates = record.get("templates") or {}
            sentences = render(templates, fresh) if templates else {}
            if not any(moved) and all(record.get(field) == text for field, text in sentences.items()):
                continue
            if not templates:
                by_hand.append(records.ref(record))
                continue
            new = records.append(root, kind, {**{k: v for k, v in record.items() if k != "version"}, "readings": fresh, **sentences,
                                              "created": datetime.date.today().isoformat()})
            written.append(records.ref(new))
    return {"restated": written, "by_hand": by_hand}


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
                measured = reading.get("measured")
                found.append({"kind": kind, "record": records.ref(record), "name": reading["name"], "units": reading["units"],
                              "stored": reading[key], "now": value, "moved": has_moved(reading[key], value),
                              "measured": measured, "ratio": value / measured if measured else None, "relation": record.get("relation")})
    return found


def relations_in_doubt(found: list[dict]) -> list[dict]:
    """Citations whose relation no longer fits their readings, from what ``stale`` found.

    Only readings that say what they were measured as can be judged. ``supports`` is in doubt when one of them is
    further than 30% from the measurement; ``differs`` when all of them are within it. A source that gives a range
    may still be supported outside 30% of its centre, so this is a list for a person to read, not a verdict.
    """
    by_record = {}
    for f in found:
        if f["kind"] == "citations" and f["ratio"] is not None:
            by_record.setdefault(f["record"], []).append(f)
    doubt = []
    for record, entries in by_record.items():
        inside = [abs(f["ratio"] - 1) <= WITHIN for f in entries]
        relation = entries[0]["relation"]
        if (relation == "supports" and not all(inside)) or (relation == "differs" and all(inside)):
            doubt.append({"record": record, "relation": relation, "ratios": {f["name"]: round(f["ratio"], 2) for f in entries}})
    return doubt
