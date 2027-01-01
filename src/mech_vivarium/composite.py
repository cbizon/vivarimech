"""Build and run a twin-arm composite from component records.

Each component is one ``RoadRunnerProcess``. Its declared inputs and outputs become
ports wired to ``observables/<name>``, so two components are coupled exactly when
one's output has the same name as another's input. The stores are initialized from
the models' initial values. ``healthy`` and ``perturbed``
arms are the same normal model; they differ only in ``multipliers``.

The two arms are two sets of settings on one model. A setting is ``{"component",
"parameter", "factor"}``, which multiplies the parameter, or ``{"component", "parameter",
"value"}``, which sets it: a switch such as sex is 0 or 1 and cannot be reached by
multiplying. ``reference`` settings make the first arm and ``perturbation`` settings the
second. With no reference the first arm is the model as written, a healthy adult man; its
name in records, "healthy", dates from when that was the only choice. A proposed change to
the model applies to both arms, and composes with their settings.
"""

from functools import cache
import hashlib
from pathlib import Path

import antimony
from process_bigraph import Composite

from mech_vivarium.document import ARMS, make_core
from mech_vivarium import records
from mech_vivarium.records import record_path, ref
from mech_vivarium.roadrunner_process import load_runner


def model_path(root, component: dict) -> Path:
    """The component's model file, checked against the hash its record pins."""
    path = record_path(root, "components", component["id"], component["version"]).parent / component["model"]["file"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != component["model"]["sha256"]:
        raise ValueError(f"{path} does not match the sha256 pinned by {ref(component)}")
    return path


def model_text(root, component: dict) -> str:
    """The component's model as Antimony text, converting from SBML if that is how it is stored.

    Antimony is what a person or the worker reads and edits; an imported SBML model is
    shown and proposed against in the same form.
    """
    path = model_path(root, component)
    if component["model"]["format"] == "antimony":
        return path.read_text()
    antimony.clearPreviousLoads()
    if antimony.loadSBMLFile(str(path)) < 0:
        raise ValueError(f"Antimony could not read {path}: {antimony.getLastError()}")
    return antimony.getAntimonyString(antimony.getMainModuleName())


@cache
def _parameter_values(path: str, modified: int, size: int) -> dict[str, float]:
    """Every parameter of a model file with its value as written. Loading a model compiles it, which takes about a
    second for the larger ones, so it is done once per file and not once per parameter asked for."""
    runner = load_runner(path)
    return {name: float(runner[name]) for name in runner.model.getGlobalParameterIds()}


def parameter_value(root, component: dict, parameter: str) -> float:
    path = model_path(root, component)
    stat = path.stat()
    values = _parameter_values(str(path), stat.st_mtime_ns, stat.st_size)
    if parameter not in values:
        raise KeyError(f"{parameter!r} is not a parameter of {ref(component)}")
    return values[parameter]


def depends_on(components: list[dict], observable: str) -> list[str]:
    """The component that produces ``observable`` and everything upstream of it."""
    producers = {port["name"]: component for component in components for port in component["outputs"]}
    if observable not in producers:
        raise KeyError(f"no component in {[ref(c) for c in components]} outputs {observable!r}")
    found, queue = {}, [producers[observable]]
    while queue:
        component = queue.pop()
        if component["id"] in found:
            continue
        found[component["id"]] = component
        queue.extend(producers[port["name"]] for port in component["inputs"])
    return sorted(ref(component) for component in found.values())


def with_providers(root, components: list[dict]) -> list[dict]:
    """The components plus whatever else is needed to feed their inputs.

    A component may read a quantity another component writes. A model that names the
    reader and not the writer cannot run, so the writer is added: the library's one live
    component that writes that name. Repeats until every input is fed.
    """
    components = list(components)
    while True:
        written = {port["name"] for component in components for port in component["outputs"]}
        unmet = sorted({port["name"] for component in components for port in component["inputs"]} - written)
        if not unmet:
            return components
        have = {component["id"] for component in components}
        writers = [c for c in records.latest(root, "components")
                   if c["id"] not in have and not c.get("alternative_to") and c.get("adopted_as") != "rejected"
                   and unmet[0] in {port["name"] for port in c["outputs"]}]
        if len(writers) != 1:
            raise KeyError(f"input {unmet[0]!r} is written by {[c['id'] for c in writers] or 'no component'}; "
                           "the model cannot be completed")
        components.append(writers[0])


def _arm(root, components: list[dict], multipliers: list[dict], interval: float) -> dict:
    known = {component["id"] for component in components}
    for multiplier in multipliers:
        if multiplier["component"] not in known:
            raise KeyError(f"multiplier targets {multiplier['component']!r}, which is not in the model")
    arm = {"observables": {}}
    for component in components:
        factors, values = {}, {}
        for multiplier in multipliers:
            if multiplier["component"] == component["id"]:
                name = multiplier["parameter"]
                if multiplier.get("value") is not None:
                    values[name] = float(multiplier["value"])
                else:
                    factors[name] = factors.get(name, 1.0) * float(multiplier["factor"])
        inputs = [port["name"] for port in component["inputs"]]
        outputs = [port["name"] for port in component["outputs"]]
        # Start the stores at the model's own initial values. Left unset, they were 0 at
        # t=0 here, and the downstream component saw zero input for its first interval.
        runner = load_runner(str(model_path(root, component)))
        for name in (*values, *factors):
            if name not in runner.model.getGlobalParameterIds():
                raise KeyError(f"{name!r} is not a parameter of {ref(component)}")
        for name, value in values.items():  # set first, then multiply: a factor on a set value scales that value
            runner[name] = value
        for name, factor in factors.items():
            runner[name] = runner[name] * factor
        arm["observables"].update({name: float(runner[name]) for name in outputs})
        arm[component["id"]] = {
            "_type": "process",
            "address": "local:RoadRunnerProcess",
            "interval": interval,
            "config": {
                "model_path": str(model_path(root, component)),
                "set_inputs": inputs,
                "scale_inputs": [],
                "observe": outputs,
                "settings": values,
                "multipliers": factors,
                "integrator": {},
            },
            "inputs": {name: ["observables", name] for name in inputs},
            "outputs": {name: ["observables", name] for name in outputs},
        }
    return arm


def setting_text(setting: dict) -> str:
    """A setting as words: ``ATP7B_germline x 0.05`` or ``female = 1``."""
    late = " after the history" if setting.get("after_history") else ""
    if setting.get("value") is not None:
        return f"{setting['parameter']} = {float(setting['value']):g}{late}"
    return f"{setting['parameter']} x {float(setting['factor']):g}{late}"


def build_document(root, components, perturbation=(), change=(), interval=1.0, reference=()) -> dict:
    return {
        "healthy": _arm(root, components, [*change, *reference], interval),
        "perturbed": _arm(root, components, [*change, *perturbation], interval),
    }


SLACK = 1e-6  # of one coupling interval; see run


def _apply_at_period_start(arm_state: dict, components: list[dict], settings: list[dict], interval: float, restore: dict) -> None:
    """Apply a period's settings to the running processes of one arm, and give them the period's interval.

    A period's settings are in force for that period only. ``restore`` holds, for each parameter an earlier period
    set, the value it had before any period touched it; those values are put back first. The period's own settings
    are then applied to what is running: values set, then factors multiplied, as at the start of a run. A setting
    may name a species: its amount is set or scaled once, when the period starts (a dose given), and is not put back.
    """
    known = {component["id"] for component in components}
    for setting in settings:
        if setting["component"] not in known:
            raise KeyError(f"multiplier targets {setting['component']!r}, which is not in the model")
    for component in components:
        runner = arm_state[component["id"]]["instance"].runner
        held = restore.setdefault(component["id"], {})
        parameters, species = runner.model.getGlobalParameterIds(), runner.model.getFloatingSpeciesIds()
        mine = [setting for setting in settings if setting["component"] == component["id"]]
        for setting in mine:
            if setting["parameter"] not in parameters and setting["parameter"] not in species:
                raise KeyError(f"{setting['parameter']!r} is not a parameter or a species of {ref(component)}")
        for name, value in held.items():
            runner[name] = value
        for setting in mine:
            if setting["parameter"] in parameters:
                held.setdefault(setting["parameter"], float(runner[setting["parameter"]]))
        for setting in mine:  # set first, then multiply, as at the start of a run
            if setting.get("value") is not None:
                runner[setting["parameter"]] = float(setting["value"])
        for setting in mine:
            if setting.get("value") is None:
                runner[setting["parameter"]] = runner[setting["parameter"]] * float(setting["factor"])
        arm_state[component["id"]]["interval"] = interval


def current_settings(components: list[dict], settings) -> list[dict]:
    """Settings as the components now take them.

    A component whose structure changed may have lost a setting that stored tests use: C-reactive protein stopped
    being something set and became something computed. The component then says which setting stands in its place
    and how a value carries over (``replaced_settings``: ``parameter``, ``by``, ``factor``), and a test written
    against the old setting still runs. A set value is multiplied by ``factor``; a multiplying setting is carried
    over as it is, the two being proportional.
    """
    replaced = {(component["id"], entry["parameter"]): entry
                for component in components for entry in component.get("replaced_settings") or []}
    current = []
    for setting in settings:
        while (setting["component"], setting["parameter"]) in replaced:
            entry = replaced[setting["component"], setting["parameter"]]
            setting = {**setting, "parameter": entry["by"]}
            if setting.get("value") is not None:
                setting["value"] = float(setting["value"]) * float(entry["factor"])
        current.append(setting)
    return current


PERIOD_FIELDS = {"days", "interval_days", "perturbation", "reference"}


def check_periods(periods, read_at=None) -> list[float]:
    """Raise unless the periods and the times to read at are well formed; returns the times, in days from the start.

    A period is ``{"days", "interval_days"}`` with, optionally, the settings in force during it for each arm
    (``perturbation``, ``reference``). With no time stated the run is read once, at the end of the last period.
    """
    if not isinstance(periods, list) or not periods:
        raise ValueError("periods is a list of at least one period")
    for period in periods:
        if not isinstance(period, dict) or set(period) - PERIOD_FIELDS or not {"days", "interval_days"} <= set(period):
            raise ValueError(f"a period is {sorted(PERIOD_FIELDS)} with days and interval_days, got {period}")
        days, interval = float(period["days"]), float(period["interval_days"])
        if days <= 0 or interval <= 0:
            raise ValueError(f"a period's days and interval_days must be positive, got {days} and {interval}")
        if abs(days / interval - round(days / interval)) > SLACK:
            # As for a history: the processes step in whole intervals, and the next period's settings would be
            # applied at the last step before this one's end.
            raise ValueError(f"a period of {days} days is not a whole number of its {interval}-day intervals")
        for setting in [*(period.get("perturbation") or []), *(period.get("reference") or [])]:
            if setting.get("after_history"):
                raise ValueError("a setting in a period is in force during that period; after_history does not apply")
    total = sum(float(period["days"]) for period in periods)
    times = [total] if read_at is None else [float(time) for time in read_at]
    for time in times:
        start = 0.0
        for period in periods:
            days, interval = float(period["days"]), float(period["interval_days"])
            if time <= start + days + interval * SLACK:
                steps = (time - start) / interval
                # A time on the boundary of two periods is the end of the earlier one.
                if time <= start or abs(steps - round(steps)) > SLACK:
                    raise ValueError(f"a run can be read only at the end of a coupling interval, and {time:g} days is not one")
                break
            start += days
        else:
            raise ValueError(f"cannot read at {time:g} days: the periods end at {total:g}")
    return times


def run(root, components, perturbation=(), change=(), duration=1.0, interval=1.0, reference=(), history=None,
        periods=None, read_at=None):
    """Final observables of both arms after ``duration`` (model time units).

    ``history`` is ``(days, interval)``: the person's past, run first at its own, usually coarser, interval. A setting
    marked ``after_history`` is applied when the history ends, as a dose given or a treatment started in someone
    who has had a disease for years; the others hold from the start. ``duration`` then counts from the end of the
    history.

    ``periods`` states the run instead as an ordered list of periods, each ``{"days", "interval_days"}`` with the
    settings in force during it (``perturbation`` for the second arm, ``reference`` for the first): a dose, a washout
    and a second dose; a treatment started and later stopped. ``perturbation`` and ``reference`` then hold through
    every period, and a period's own settings are applied on top of them when it starts and taken off when it ends.
    ``duration``, ``interval`` and ``history`` are not used. With ``read_at``, a list of times in days from the start
    of the first period, the result is a list with the observables of both arms at each of those times, in the order
    given; without it, the observables at the end of the last period.
    """
    perturbation, reference = current_settings(components, perturbation), current_settings(components, reference)
    late = {"healthy": [s for s in reference if s.get("after_history")], "perturbed": [s for s in perturbation if s.get("after_history")]}
    if periods is not None:
        if history is not None or late["healthy"] or late["perturbed"]:
            raise ValueError("a run in periods has no history and no setting marked after_history: state the history as the first period")
        times = check_periods(periods, read_at)
        stages = [(float(period["days"]), float(period["interval_days"]),
                   {"healthy": current_settings(components, period.get("reference") or []),
                    "perturbed": current_settings(components, period.get("perturbation") or [])}) for period in periods]
    elif read_at is not None:
        raise ValueError("read_at is for a run in periods")
    elif history is None:
        if late["healthy"] or late["perturbed"]:
            raise ValueError("a setting is marked after_history and the run has no history")
        stages, times = [(duration, interval, {arm: [] for arm in ARMS})], [duration]
    else:
        days, coarse = history
        if abs(days / coarse - round(days / coarse)) > SLACK:
            # The processes step in whole intervals. A history that is not a whole number of them ends between two
            # steps, and what is held back for the end of the history would be applied at the last step before it:
            # a dose given up to one interval early, with nothing to show for it.
            raise ValueError(f"a history of {days} days is not a whole number of its {coarse}-day intervals")
        # A history is a first period, and the settings held back are those of the second.
        stages, times = [(days, coarse, {arm: [] for arm in ARMS}), (duration, interval, late)], [days + duration]

    document = build_document(root, components, [s for s in perturbation if not s.get("after_history")], change, stages[0][1],
                              [s for s in reference if not s.get("after_history")])
    composite = Composite({"state": document}, core=make_core())
    restore = {arm: {} for arm in ARMS}
    read, start = {}, 0.0
    for index, (days, step, settings) in enumerate(stages):
        if index or settings["healthy"] or settings["perturbed"]:
            for arm in ARMS:
                _apply_at_period_start(composite.state[arm], components, settings[arm], step, restore[arm])
        if not index:
            # Settings of the first period are in force from the start, so the stores start from the model as set:
            # a downstream component would otherwise read, for its first interval, values from before them.
            for arm in ARMS:
                for component in components:
                    if any(setting["component"] == component["id"] for setting in settings[arm]):
                        runner = composite.state[arm][component["id"]]["instance"].runner
                        composite.state[arm]["observables"].update({port["name"]: float(runner[port["name"]]) for port in component["outputs"]})
        # A process takes a step only if it ends by the end of the run, and steps that should add up to the run's
        # length can overshoot it by a rounding error. Without the slack the last step of a period may be left
        # out, and the next period's settings would then reach a process still a whole interval in the past.
        done = 0.0
        for time in sorted({time for time in times if start < time <= start + days + step * SLACK and time < start + days - step * SLACK}):
            composite.run(time - start - done + step * SLACK)
            done = time - start
            read[time] = {arm: dict(composite.state[arm]["observables"]) for arm in ARMS}
        composite.run(days - done + step * SLACK)
        start += days
        for time in times:
            if abs(time - start) <= step * SLACK:
                read[time] = {arm: dict(composite.state[arm]["observables"]) for arm in ARMS}
    return [read[time] for time in times] if read_at is not None else read[times[0]]


def trajectory(root, components, perturbation=(), duration=1.0, points=60, interval=None) -> dict:
    """Observables of both arms over time: ``{"time": [...], "healthy": {name: [...]}, "perturbed": {...}}``.

    The run is cut into ``points`` equal steps, which are also the coupling interval. With ``interval`` the components
    exchange values at that interval instead, as in ``run``: there is a point after each interval and one at the end
    of the run, and the last point is what ``run`` gives for the same settings, duration and interval.
    """
    perturbation = current_settings(components, perturbation)
    step = duration / points if interval is None else float(interval)
    composite = Composite({"state": build_document(root, components, perturbation, (), step)}, core=make_core())
    series = {"time": [0.0], **{arm: {name: [value] for name, value in composite.state[arm]["observables"].items()}
                                for arm in ARMS}}
    if interval is None:
        times, slack = [index * step for index in range(1, points + 1)], 0.0
    else:
        # The same slack as in run: a process takes a step only if it ends by the time run to.
        whole, slack = int(duration / step + SLACK), step * SLACK
        times = [index * step for index in range(1, whole + 1)] + ([float(duration)] if duration - whole * step > slack else [])
    done = 0.0
    for time in times:
        composite.run(time - done + slack)
        done = time
        series["time"].append(time)
        for arm in ARMS:
            for name, value in composite.state[arm]["observables"].items():
                series[arm][name].append(value)
    return series
