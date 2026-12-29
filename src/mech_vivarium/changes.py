"""Accept a proposed change: write the new versions and re-run what depended on them.

Accepting is three steps, recorded together as one ``changes`` record:

1. Regress. The check is run fresh against the current head, so the report that
   justifies the change is always about the versions being replaced.
2. Write new versions. A parameter change is the next version of the component with
   the value edited in its model file. A swap makes the alternative's model the next
   version of the base component; the description keeps what it said and adds what the
   alternative says, and bases the alternative does not restate stay as the base has them.
   Assumptions follow: the ones the new version drops
   stop applying to the component, the ones it brings start applying, and parameter
   assumptions are brought in line with the new model.
3. Reconcile. Tests that depend on a replaced version are stale. Each is re-run from its
   stored spec against the new versions. The test record does not change: its result under
   the present components is derived and kept beside the records (``records.current``).

Nothing is deleted. The old component version, its model file and the old test
versions stay, so any earlier state can be rebuilt and re-run.
"""

import datetime
import hashlib
import math
import re

import yaml

from mech_vivarium import compare, composite, definitions, records
from mech_vivarium.regression import _describe, _judged, proposal_changes, regress
from mech_vivarium.runner import execute_many, inputs_for, run_metadata


def _today() -> str:
    return datetime.date.today().isoformat()


def _write_component(root, component: dict, model_text: str, **fields) -> dict:
    """Append the next version of a component with a new model file."""
    version = component["version"] + 1
    directory = records.record_path(root, "components", component["id"], version).parent
    file_name = f"v{version}.ant"
    with (directory / file_name).open("x") as handle:
        handle.write(model_text)
    model = {"file": file_name, "format": "antimony", "sha256": hashlib.sha256(model_text.encode()).hexdigest()}
    return records.append(root, "components", {**component, **fields, "model": model, "created": _today()})


def _revise(root, assumption: dict, **fields) -> dict:
    return records.append(root, "assumptions", {**assumption, **fields, "created": _today()})


def parameter_assumption_id(root, component: dict, name: str) -> str:
    """The id of the assumption about one parameter of a component.

    Ids are lower case, and a model can hold, at once or one after the other, two parameters that differ only in case
    (``k_bile``, a rate, and ``K_bile``, a half-saturation). The plain id stays with the name that had it first; the
    other carries ``-capital`` or ``-lower``, so the two never share a record.
    """
    plain = f"assume-param-{component['id']}-{name.replace('_', '-').lower()}"
    if records.versions(root, "assumptions", plain):
        first = records.read(root, "assumptions", plain, 1)["parameter"]["name"]
        if first != name:
            return plain + ("-capital" if name != name.lower() else "-lower")
    return plain


def sync_parameter_assumptions(root, component_id: str, note: str = "") -> list[str]:
    """Bring parameter assumptions in line with the latest version of a component.

    Writes one for each parameter that has none, a new version where the value
    changed, and a new version that no longer applies where the parameter is gone.
    """
    component = records.read(root, "components", component_id)
    by_id = {a["id"]: a for a in records.latest(root, "assumptions") if (a.get("parameter") or {}).get("component") == component_id}
    # Each parameter is looked up by the id its assumption has, not by the name the latest version happens to carry.
    existing = {p["name"]: by_id[parameter_assumption_id(root, component, p["name"])] for p in component["parameters"]
                if parameter_assumption_id(root, component, p["name"]) in by_id}
    gone = {a["parameter"]["name"]: a for a in by_id.values() if a["id"] not in {parameter_assumption_id(root, component, p["name"]) for p in component["parameters"]}}
    written = []
    for parameter in component["parameters"]:
        name = parameter["name"]
        value = composite.parameter_value(root, component, name)
        claim = (f"{name} in {component['name'].lower()} is about {value:g} {parameter['units']}, "
                 "and is a constant.")
        described = {"component": component_id, "name": name, "value": value, "units": parameter["units"]}
        if name not in existing:
            written.append(records.append(root, "assumptions", {
                "id": parameter_assumption_id(root, component, name),
                "claim": claim,
                "kind": "parameter",
                "context": component["context"],
                "applies_to": [component_id],
                "evidence": {"for": [], "against": []},
                "alternative": "None stated.",
                "standing": f"Unexamined. {parameter['basis']}",
                "parameter": described,
                "created": _today(),
            }))
        elif existing[name]["parameter"]["name"] != name or existing[name]["parameter"]["value"] != value or component_id not in existing[name]["applies_to"]:
            written.append(_revise(root, existing[name], claim=claim, parameter=described, applies_to=[component_id],
                                   standing=f"{existing[name]['standing'].rstrip()}\n{note} {parameter['basis']}".strip()))
    for name, assumption in gone.items():
        if assumption["applies_to"]:
            written.append(_revise(root, assumption, applies_to=[],
                                   standing=f"{assumption['standing'].rstrip()}\n{note} {name} is not a parameter of "
                                            f"{records.ref(component)}, so this no longer applies.".strip()))
    return [records.ref(assumption) for assumption in written]


def _apply_parameter(root, change: dict, note: str) -> dict:
    component = records.read(root, "components", change["component"])
    name, value = change["parameter"], float(change["value"])
    old = composite.parameter_value(root, component, name)
    text = composite.model_path(root, component).read_text()
    pattern = re.compile(rf"^(\s*{re.escape(name)}\s*=\s*)([^;]+)(;)", re.MULTILINE)
    if len(pattern.findall(text)) != 1:
        raise ValueError(f"expected exactly one assignment of {name} in the model of {records.ref(component)}")
    parameters = [{**p, "basis": f"{note} Was {old:g}; before that: {p['basis']}"} if p["name"] == name else p
                  for p in component["parameters"]]
    # The value is written in full. Six significant digits, as ":g" gives, lost the rest of a value that had more,
    # and the check below then failed with the new version already in the store.
    new_text = pattern.sub(rf"\g<1>{value!r}\g<3>", text)
    if float(pattern.search(new_text).group(2)) != value:
        raise RuntimeError(f"the model text of {records.ref(component)} would not carry {name} = {value!r}")
    written = _write_component(root, component, new_text, parameters=parameters)
    # Read back through the model loader, which keeps about fifteen digits; an exact comparison fails on a value with more.
    if not math.isclose(composite.parameter_value(root, written, name), value, rel_tol=1e-12, abs_tol=0.0):
        raise RuntimeError(f"{records.ref(written)} does not carry {name} = {value}")
    return written


def _carried_description(base: dict, alternative: dict, note: str) -> str:
    """What the component says once an alternative is adopted: all it said before, then what this adoption changes.

    An alternative describes itself as a difference from one version of its base ("Same as ... v34 except ..."), so its
    text alone drops everything earlier versions said. The description stays one text: the earlier description as it
    stood, a blank line, one line naming the version, the proposal and the alternative, and under it the alternative's
    own text. Each adoption adds one such section at the end, so the next adoption extends the result the same way.
    """
    return (f"{base['description'].rstrip()}\n\nFrom v{base['version'] + 1}. {note} Model taken from {records.ref(alternative)}.\n"
            f"{alternative['description'].strip()}")


def _carried_parameters(root, base: dict, alternative: dict) -> list[dict]:
    """The alternative's parameters, with the base's present basis for each one the alternative does not restate.

    An alternative copies the entries of the parameters it keeps from the base as the base stood when it was written.
    A basis corrected on the base after that would be lost at adoption. A basis is unrestated when it is word for word
    one that some version of the base has carried; the base's present basis then stands, provided the two models give
    the parameter the same value, since a basis describes a value. Anything else is the alternative's own statement.
    """
    present = {p["name"]: p["basis"] for p in base["parameters"]}
    carried = {(p["name"], p["basis"]) for version in records.versions(root, "components", base["id"])
               for p in records.read(root, "components", base["id"], version)["parameters"]}
    parameters = []
    for parameter in alternative["parameters"]:
        name = parameter["name"]
        unrestated = (name, parameter["basis"]) in carried and parameter["basis"] != present.get(name, parameter["basis"])
        if unrestated and composite.parameter_value(root, alternative, name) == composite.parameter_value(root, base, name):
            parameter = {**parameter, "basis": present[name]}
        parameters.append(parameter)
    return parameters


def _apply_swap(root, change: dict, note: str) -> tuple[dict, list[str]]:
    base = records.read(root, "components", change["replace"])
    alternative = records.read(root, "components", change["with"])
    if alternative.get("alternative_to") != base["id"]:
        raise ValueError(f"{alternative['id']} is not recorded as an alternative to {base['id']}")
    text = composite.model_path(root, alternative).read_text()
    written = _write_component(
        root, base, text,
        name=alternative["name"], description=_carried_description(base, alternative, note), inputs=alternative["inputs"],
        outputs=alternative["outputs"], parameters=_carried_parameters(root, base, alternative),
        evidence=[*(base.get("evidence") or []), f"{note} Model taken from {records.ref(alternative)}."],
        # Settings that earlier structures took and this one, or one before it, replaced: stored tests still use them.
        replaced_settings=[*(base.get("replaced_settings") or []), *(alternative.get("replaced_settings") or [])],
    )
    # The alternative's fluxes are now the base's; their definitions come with them.
    described = definitions.fluxes_of(root, alternative["id"])
    if described:
        definitions.record(root, base["id"], described)
    # The alternative is now the base. Say so on it, so it stops being offered as an alternative.
    records.append(root, "components", {**alternative, "adopted_as": records.ref(written), "created": _today()})
    revised = []
    dropped = set(alternative.get("differs_by") or [])
    for assumption in records.latest(root, "assumptions"):
        if assumption.get("parameter"):
            continue
        applies = set(assumption["applies_to"])
        if assumption["id"] in dropped and base["id"] in applies:
            revised.append(_revise(root, assumption, applies_to=sorted(applies - {base["id"]}),
                                   standing=f"{assumption['standing'].rstrip()}\n{note} Dropped from "
                                            f"{records.ref(written)}; it still describes {records.ref(base)}."))
        elif alternative["id"] in applies and base["id"] not in applies:
            revised.append(_revise(root, assumption, applies_to=sorted(applies | {base["id"]}),
                                   standing=f"{assumption['standing'].rstrip()}\n{note} Now also rests under "
                                            f"{records.ref(written)}."))
    return written, [records.ref(assumption) for assumption in revised]


def amend(root, amendment: dict) -> list[dict]:
    """Correct what records say without changing any model: a component's description and parameter bases, and the
    wording of assumptions.

    A review can find that a record misstates what the model does, or what a number rests on, while the model itself
    is right. The correction is the next version of the record with the same model text. ``amendment`` has ``reason``
    (why the records were wrong), and any of ``components`` (each with ``id`` and ``description`` and/or ``bases``, a
    map from parameter name to its corrected basis) and ``assumptions`` (each with ``id`` and the fields to restate:
    ``claim``, ``alternative``, ``standing``).
    """
    unknown = amendment.keys() - {"id", "reason", "components", "assumptions"}
    if unknown or not str(amendment.get("reason") or "").strip():
        raise ValueError(f"an amendment has a reason and components or assumptions; unknown {sorted(unknown)}")
    written = []
    for entry in amendment.get("components") or []:
        if entry.keys() - {"id", "description", "bases"} or not (entry.get("description") or entry.get("bases")):
            raise ValueError(f"an amended component has id and description or bases, got {sorted(entry)}")
        component = records.read(root, "components", entry["id"])
        bases = entry.get("bases") or {}
        missing = sorted(set(bases) - {p["name"] for p in component["parameters"]})
        if missing:
            raise ValueError(f"{records.ref(component)} has no parameters {missing}")
        parameters = [{**p, "basis": bases[p["name"]].strip()} if p["name"] in bases else p for p in component["parameters"]]
        fields = {"parameters": parameters, **({"description": entry["description"].strip()} if entry.get("description") else {})}
        new = _write_component(root, component, composite.model_text(root, component), **fields)
        written.append({"wrote": "component", "ref": records.ref(new), "model": "unchanged"})
        sync_parameter_assumptions(root, component["id"], note=f"Basis restated on {_today()}: {amendment['reason'].strip()}")
    for entry in amendment.get("assumptions") or []:
        if entry.keys() - {"id", "claim", "alternative", "standing"} or len(entry) < 2:
            raise ValueError(f"an amended assumption has id and claim, alternative or standing, got {sorted(entry)}")
        assumption = records.read(root, "assumptions", entry["id"])
        new = _revise(root, {k: v for k, v in assumption.items() if k != "version"}, **{k: v.strip() for k, v in entry.items() if k != "id"})
        written.append({"wrote": "assumption", "ref": records.ref(new)})
    return written


def stale_tests(root) -> list[dict]:
    """Tests whose result has not been derived for the components as they now are."""
    return [test for test in records.latest(root, "tests", include_superseded=True, as_stored=True)
            if not records.up_to_date(root, test["run"]["depends_on"]) and not records.is_history(root, test)
            and records.derived_result(root, test) is None]


def reconcile(root) -> list[dict]:
    """Derive the result of every stale test under the latest versions.

    The test record is not touched: what a test is has not changed, only what the model gives for it. The result is
    kept beside the records, one per test, in place of the one before.
    """
    reconciled = []
    stale = stale_tests(root)
    memo = {}
    prepared = [inputs_for(root, test["run"]["inputs"]["spec"], memo) for test in stale]
    # Compute every run first, in parallel; then write the results one at a time.
    results = execute_many(root, [(inputs, ()) for _, inputs in prepared])
    for test, (components, inputs), result in zip(stale, prepared, results):
        before = _last_outcome(root, test)
        comparison = test["run"]["inputs"]["spec"].get("comparison")
        records.write_result(root, test, result["prediction"], result["outcome"], {
            **run_metadata(),
            "depends_on": composite.depends_on(components, comparison["observable"]) if comparison else [],
            "inputs": inputs,
        })
        # "before" and "after" name the same test: its record stays as it is while its result moves.
        reconciled.append({"before": records.ref(test), "after": records.ref(test),
                           "outcome_before": before, "outcome_after": result["outcome"]})
    return reconciled


def _last_outcome(root, test: dict) -> str:
    """The outcome a test had before its result went stale: its last derived result, or the one it was written with."""
    path = records.result_path(root, test["id"])
    if path.exists():
        kept = yaml.safe_load(path.read_text())
        if kept["test"] == records.ref(test):
            return kept["outcome"]
    return test["outcome"]


def _fresh_regression(root, proposal: dict) -> dict | None:
    """The stored regression of this proposal, if nothing it rests on has changed since it was run.

    A regression is usually run and read before a change is accepted. Running it again would give
    the same report as long as every test it covered is still the latest version of that test, no
    test has come to depend on the changed components since, and the components are unchanged.
    """
    if not records.versions(root, "regressions", proposal["id"]):
        return None
    report = records.read(root, "regressions", proposal["id"])
    if report["proposal"] != proposal:
        return None
    tests = {records.ref(test): test for test in records.latest(root, "tests")}
    covered = {entry["test"] for entry in report["tests"]} | set(report["not_dependent"])
    same_components = report["changes"] == [_describe(root, change) for change in proposal_changes(proposal)]
    if covered != tests.keys() or not same_components:
        return None
    # A test keeps its version when another change moves its result, so the report must also start from the results
    # the tests have now.
    for entry in report["tests"]:
        now, then = _judged(tests[entry["test"]], tests[entry["test"]]), entry["before"]["value"]
        if (now is None) != (then is None) or (now is not None and not math.isclose(now, then, rel_tol=1e-9, abs_tol=1e-12)):
            return None
    return report


def accept(root, proposal: dict) -> dict:
    changes = proposal_changes(proposal)
    if stale_tests(root):
        raise RuntimeError("there are stale tests; reconcile before accepting another change")
    report = _fresh_regression(root, proposal) or regress(root, proposal)
    note = f"Changed by {proposal['id']} on {_today()}."

    new_versions, assumptions = [], []
    for change in changes:  # swaps first, so a parameter change in the same proposal edits the new model
        if "replace" in change:
            written, revised = _apply_swap(root, change, note)
            new_versions.append(records.ref(written))
            assumptions.extend(revised)
    for change in changes:
        if "parameter" in change:
            new_versions.append(records.ref(_apply_parameter(root, change, note)))
    for component_id in sorted({reference.rpartition("@v")[0] for reference in new_versions}):
        assumptions.extend(sync_parameter_assumptions(root, component_id, note))

    predicted = {entry["test"]: entry["after"]["outcome"] for entry in report["tests"]}
    reconciled = [{**entry, "as_regression_predicted": predicted.get(entry["before"]) == entry["outcome_after"]}
                  for entry in reconcile(root)]
    compare.refresh(root)  # the model changed under every undecided alternative
    return records.append(root, "changes", {
        "id": proposal["id"],
        "proposal": proposal,
        "regression": records.ref(report),
        "new_versions": new_versions,
        "assumptions": assumptions,
        "reconciled": reconciled,
        "run": run_metadata(),
    })
