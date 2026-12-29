"""Build the library browser: one self-contained HTML file.

The page holds every record version as data and renders it in the browser, so there
is nothing to serve and nothing to keep in step. It is derived from the library and
is not part of it; build it again whenever the library changes.
"""

import datetime
import json
import re
import subprocess
from pathlib import Path

import antimony

from mech_vivarium import compare, composite, records, worker
from mech_vivarium.changes import stale_tests
from mech_vivarium.queue import queue
from mech_vivarium.records import FIELDS
from mech_vivarium.resolutions import conflicts

TEMPLATE = Path(__file__).parent / "site_template.html"
MAX_SCENARIOS = 8


def _all_versions(root, kind: str) -> dict:
    directory = Path(root) / kind
    if not directory.is_dir():
        return {}
    return {path.name: [records.read(root, kind, path.name, version) for version in records.versions(root, kind, path.name)]
            for path in sorted(directory.iterdir()) if path.is_dir()}


def _base_model(root, model_id: str | None = None) -> list[dict]:
    """The components of the model under test: those of the named ``models`` record, or of the library's
    first one, together with the components they read from; or failing that every component that is neither a named alternative nor an
    unmodified import."""
    model_id = model_id or worker.default_model(root)
    if model_id:  # with the components its own read from, as every run of it has them
        return composite.with_providers(root, [records.read(root, "components", component_id)
                                               for component_id in records.read(root, "models", model_id)["components"]])
    return [c for c in records.latest(root, "components") if not c.get("alternative_to") and not c.get("source")]


def _scenarios(root, model: list[dict]) -> list[dict]:
    """A time course for each distinct perturbation the stored tests ran against the model."""
    ids = [component["id"] for component in model]
    found: dict[str, dict] = {}
    for test in records.latest(root, "tests"):
        conditions = test["context"]["conditions"]
        if not conditions or not set(test["run"]["inputs"]["spec"]["model"]) <= set(ids):
            continue
        perturbation = conditions.get("perturbation") or []
        # The time courses are drawn against the model as written, from its start, under one set of settings.
        if conditions.get("reference") or conditions.get("history_days") is not None or conditions.get("periods") is not None:
            continue
        key = json.dumps([perturbation, conditions["duration_days"]], sort_keys=True)
        entry = found.setdefault(key, {"perturbation": perturbation, "duration": conditions["duration_days"], "tests": []})
        entry["tests"].append(records.ref(test))
    scenarios = sorted(found.values(), key=lambda entry: -len(entry["tests"]))[:MAX_SCENARIOS]
    for entry in scenarios:
        changes = ", ".join(composite.setting_text(m) for m in entry["perturbation"]) or "no perturbation"
        entry["label"] = f"{changes}, {entry['duration']:g} days"
        entry["series"] = composite.trajectory(root, model, entry["perturbation"], float(entry["duration"]))
    return scenarios


def structure(root, component: dict) -> dict:
    """Species, reactions and assignment rules of an Antimony component, for drawing it.

    Each reaction carries its rate law and the parameters that appear in it, so a
    diagram can show which flux a transporter gates.
    """
    text = composite.model_text(root, component)
    antimony.clearPreviousLoads()
    path = composite.model_path(root, component)
    loaded = antimony.loadAntimonyString(text) if component["model"]["format"] == "antimony" else antimony.loadSBMLFile(str(path))
    if loaded < 0:
        raise ValueError(f"Antimony failed to load the model of {records.ref(component)}: {antimony.getLastError()}")
    module = antimony.getMainModuleName()
    parameters = {parameter["name"] for parameter in component["parameters"]}
    names, rates = antimony.getReactionNames(module), antimony.getReactionRates(module)
    reactants, products = antimony.getReactantNames(module), antimony.getProductNames(module)
    species = sorted({name for side in (*reactants, *products) for name in side})
    return {
        "species": [{"id": name, "compartment": antimony.getCompartmentForSymbol(module, name)} for name in species],
        "reactions": [{"id": names[i], "reactants": list(reactants[i]), "products": list(products[i]), "rate": rates[i],
                       "parameters": sorted(parameters & set(re.findall(r"[A-Za-z_]\w*", rates[i])))}
                      for i in range(len(names))],
        "rules": {name: "".join(expression.split())
                  for name, expression in re.findall(r"^\s*(\w+)\s*:=\s*([^;]+);", text, re.MULTILINE)},
        "inputs": [port["name"] for port in component["inputs"]],
    }


def drawable(root, components: list[dict]) -> dict:
    """The structure of each component version, leaving out superseded versions whose model no longer loads.

    The store is append-only, so a version written with a broken model stays. Its page then has no diagram. A
    current version that does not load is an error.
    """
    current = {records.ref(c) for c in records.latest(root, "components")}
    structures = {}
    for component in components:
        try:
            structures[records.ref(component)] = structure(root, component)
        except ValueError:
            if records.ref(component) in current:
                raise
    return structures


def build_data(root, model_id: str | None = None) -> dict:
    root = Path(root)
    all_records = {kind: _all_versions(root, kind) for kind in FIELDS}
    components = [version for versions in all_records["components"].values() for version in versions]
    structures = drawable(root, components)
    model = _base_model(root, model_id)
    pending = {(item["kind"], item["target"]) for item in worker.pending(root)}
    commit = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return {
        "generated": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "commit": commit.stdout.strip() or None,
        "records": all_records,
        "model": [records.ref(component) for component in model],
        "model_id": model_id or worker.default_model(root),
        "model_listed": records.read(root, "models", model_id or worker.default_model(root))["components"] if model_id or worker.default_model(root) else None,
        "models": [{"id": m["id"], "name": m["name"], "components": len(m["components"])} for m in records.latest(root, "models")],
        "model_source": {records.ref(c): composite.model_text(root, c) for c in components},
        "structure": structures,
        "parameter_values": {records.ref(c): {p["name"]: composite.parameter_value(root, c, p["name"])
                                              for p in c["parameters"]} if records.ref(c) in structures else {}
                             for c in components},
        "assumption_views": records.assumption_views(root),
        "separating": {records.ref(c): compare.separating(root, c)
                       for c in records.latest(root, "components") if c.get("alternative_to")},
        "conflicts": conflicts(root),
        "stale": [records.ref(test) for test in stale_tests(root)],
        "queue": [{**item, "worked": (item["kind"], item["target"]) not in pending} for item in queue(root)],
        "scenarios": _scenarios(root, model),
    }


def render(root, model_id: str | None = None) -> str:
    data = json.dumps(build_data(root, model_id), default=str).replace("</", "<\\/")
    return TEMPLATE.read_text().replace("/*DATA*/null", data)


def build(root, out: Path, model_id: str | None = None) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(root, model_id))
    return out
