"""Build the library browser: one HTML file, with the superseded record versions in files beside it.

The page holds the current version of every live record as data and renders it in the browser, so there is nothing
to serve. Versions that were superseded, and tests and claims that are history, are most of the library by size and
are seldom read: they go in ``<page>-history/`` and the page loads the one file it needs when an old version is
opened. The page works without that folder, except for those.

It is derived from the library and is not part of it; build it again whenever the library changes.
"""

import datetime
import json
import re
import subprocess
from pathlib import Path

import antimony

from mech_vivarium import compare, composite, hpo, layout, modules, phenotypes, records, worker
from mech_vivarium.changes import stale_tests
from mech_vivarium.queue import bears_on, queue
from mech_vivarium.records import FIELDS
from mech_vivarium.resolutions import conflicts

TEMPLATE = Path(__file__).parent / "site_template.html"
MAX_SCENARIOS = 8
SHARD_BYTES = 3_000_000  # of superseded records in one file


def _all_versions(root, kind: str) -> dict:
    directory = Path(root) / kind
    if not directory.is_dir():
        return {}
    return {path.name: [records.read(root, kind, path.name, version) for version in records.versions(root, kind, path.name)]
            for path in sorted(directory.iterdir()) if path.is_dir()}


def _base_model(root, model_id: str | None = None) -> list[dict]:
    """The components of the system under test: everything coupled with the named ``models`` record, or the library's
    first one (see ``modules.system``); or in a library with no model record every component that is neither a named
    alternative nor an unmodified import."""
    model_id = model_id or worker.default_model(root)
    if model_id:
        return modules.system(root, model_id)
    return [c for c in records.latest(root, "components") if not c.get("alternative_to") and not c.get("source")]


def _scenarios(root, model: list[dict]) -> list[dict]:
    """Time courses under the perturbations the stored tests ran against the model.

    The most tested ones, and for each component the most tested one that perturbs it, so that a part of the system
    with few tests can be looked at too. Unperturbed runs are left out unless there is nothing else: the healthy arm
    of any scenario is the same run.
    """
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
    ranked = sorted((e for e in found.values() if e["perturbation"]), key=lambda entry: -len(entry["tests"])) or list(found.values())[:1]
    perturbs = [{m["component"] for m in entry["perturbation"]} for entry in ranked]
    first = {next((n for n, touched in enumerate(perturbs) if component_id in touched), 0) for component_id in ids}
    scenarios = [entry for n, entry in enumerate(ranked) if n < MAX_SCENARIOS or n in first]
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


def _flows(system: list[dict], fluxes: dict, structures: dict, held: dict, crossed: list[dict], module_of: dict) -> list[dict]:
    """What the top-level diagram draws: material passing between modules, entering the body and leaving it.

    Each names the fluxes it stands for. Fluxes of one module that take one substance out by the same route (urinary
    copper from two forms of plasma copper) are drawn as one. A labelled dose is left out: it follows the copper or
    the zinc.
    """
    def label_of(component_id, reaction): return fluxes[component_id][reaction]["label"]
    flows, routes = [], {}
    between = {(c["component"], c["reaction"]) for c in crossed} | {(c["other"], mirror) for c in crossed for mirror in c["mirrors"]}
    for c in crossed:
        reaction = next(r for r in structures[c["component"]]["reactions"] if r["id"] == c["reaction"])
        substance = held.get([*reaction["reactants"], *reaction["products"]][0])
        if not modules.is_tracer(substance):
            flows.append({"id": f"{c['component']}|{c['reaction']}", "from": c["from"], "to": c["to"], "substance": substance,
                          "label": label_of(c["component"], c["reaction"]), "fluxes": [[c["component"], c["reaction"]]]})
    for component in system:
        for reaction in structures[component["id"]]["reactions"]:
            flux = fluxes.get(component["id"], {}).get(reaction["id"])
            substance = held.get([*reaction["reactants"], *reaction["products"]][0])
            if not flux or not substance or modules.is_tracer(substance) or (component["id"], reaction["id"]) in between:
                continue
            here = module_of[component["id"]]
            if flux.get("leaves_body"):
                route = routes.get((here, substance, flux["to"]))
                if route:
                    route["fluxes"].append([component["id"], reaction["id"]])
                    continue
                route = {"id": f"out|{here}|{substance}|{flux['to']}", "from": here, "to": None, "substance": substance, "label": flux["to"],
                         "fluxes": [[component["id"], reaction["id"]]]}
                routes[here, substance, flux["to"]] = route
                flows.append(route)
            elif not reaction["reactants"]:
                flows.append({"id": f"{component['id']}|{reaction['id']}", "from": None, "to": here, "substance": substance,
                              "label": flux["label"], "fluxes": [[component["id"], reaction["id"]]]})
    return flows


def system_view(root, system: list[dict], structures: dict) -> dict:
    """Everything the diagrams are drawn from: the modules and the rail at their places, what passes between them, and
    the panels of each module and each component. ``structures`` is by reference (see ``drawable``)."""
    placed = modules.placement(root, system)
    module_of = modules.every_module(root, placed)
    fluxes = {d["component"]: {f["reaction"]: f for f in d["fluxes"]} for d in records.latest(root, "definitions")}
    shape = {component["id"]: structures[records.ref(component)] for component in system}
    crossed = modules.crossings(system, shape, fluxes, module_of)
    held = modules.substances(system, shape, fluxes, crossed)
    rail_components = {i for entry in placed["rail"] for i in entry["components"]}
    values = modules.values_between(system, module_of, crossed, fluxes)
    flows = _flows(system, fluxes, shape, held, crossed, module_of)
    by_id = {component["id"]: component for component in system}
    for module in placed["modules"]:
        pools = [s["id"] for i in module["components"] for s in shape[i]["species"]]
        substances = [s for s in dict.fromkeys(held.get(p) for p in pools) if s and not modules.is_tracer(s)]
        module["holds"] = [{"substance": s, "pools": [p for p in pools if held.get(p) == s]} for s in substances]
    rail_ids = [entry["id"] for entry in placed["rail"]]
    acts: dict[tuple, list] = {}
    for value in values:
        if value["from"] in rail_ids:
            acts.setdefault((value["from"], value["to"]), [])
            if value["name"] not in acts[value["from"], value["to"]]:
                acts[value["from"], value["to"]].append(value["name"])
    drawn = layout.system_layout([{**m, "holds": max(1, len(m["holds"])) + 1} for m in placed["modules"]], placed["rail"], flows, list(acts))
    places = {m["id"]: m for m in placed["modules"]}

    def panels_of(components, home): return modules.panels(components, shape, fluxes, crossed, held, places, home)
    alone = {}
    dials = modules.gene_dials(system, shape, placed["genes"], rail_components)
    rail_parts = [by_id[i] for i in sorted(rail_components)]
    for component in records.latest(root, "components"):
        reference = records.ref(component)
        if component["id"] not in by_id and reference in structures:
            with_rail = {**shape, component["id"]: structures[reference]}
            dials.update(modules.gene_dials([component, *rail_parts], with_rail, placed["genes"], rail_components))
        if component["id"] in by_id:
            alone[reference] = panels_of([component], module_of[component["id"]])
        elif reference in structures and not component.get("adopted_as"):
            own = {component["id"]: structures[reference]}
            alone[reference] = modules.panels([component], own, fluxes, [], modules.substances([component], own, fluxes, []), {}, None)
    return {
        "modules": [{**m, "box": drawn["modules"][m["id"]]} for m in placed["modules"]],
        "rail": [{**r, "box": drawn["rail"][r["id"]]} for r in placed["rail"]],
        "flows": [{**f, **drawn["flows"][f["id"]]} for f in flows],
        "acts": [{**line, "values": acts[line["from"], line["to"]]} for line in drawn["acts"]],
        "size": [drawn["width"], drawn["height"]],
        "values": values,
        "substances": held,
        "dials": dials,
        "genes": placed["genes"],
        "module_of": module_of,
        "module_names": {entry["id"]: entry["name"] for source in (modules.read_mapping(root) or placed, placed) for entry in [*source["modules"], *source["rail"]]},
        "panels": {entry["id"]: panels_of([by_id[i] for i in entry["components"]], entry["id"]) for entry in [*placed["modules"], *placed["rail"]]},
        "component_panels": alone,
    }


def _setting_key(setting: dict) -> tuple:
    by_value = setting.get("value") is not None
    return (setting["component"], setting["parameter"], "value" if by_value else "factor", float(setting["value"] if by_value else setting["factor"]))


def matching_conditions(perturbation: list[dict], conditions: list[dict]) -> list[dict]:
    """The settable conditions a set of settings leads to: ``{"condition", "match"}`` for each.

    ``same`` when the settings are the condition's own; ``more`` when they are the condition's and others besides;
    ``dial`` when they change something the condition sets, to another value. The run length is not compared.
    """
    mine, found = {_setting_key(setting) for setting in perturbation}, []
    for condition in conditions:
        theirs = {_setting_key(setting) for setting in condition["settings"]}
        if not theirs:
            continue
        match = "same" if mine == theirs else "more" if theirs < mine else "dial" if {key[:2] for key in mine} & {key[:2] for key in theirs} else None
        if match:
            found.append({"condition": condition["id"], "match": match})
    return sorted(found, key=lambda entry: ("same", "more", "dial").index(entry["match"]))


def _to_build(entries: list[dict], terms: dict) -> list[dict]:
    """Expected terms no rule reads, the most commonly annotated first.

    Terms the annotation calls expected come before those only reported. Within each, a term with a stated frequency
    comes before one with none, by the upper end of the highest frequency any row gives (``hpo.frequency``). ``cells``
    are the frequencies as the file gives them, a frequency term by its label.
    """
    def how_often(entry):
        shares = [hpo.frequency(cell) for cell in entry.get("frequency") or []]
        return max((share[1] for share in shares if share), default=None)
    found = [{"hp": entry["hp"], "standing": entry["standing"], "share": how_often(entry), "systems": entry["systems"],
              "cells": [terms[cell]["label"] if cell in hpo.FREQUENCY_TERMS else cell for cell in entry.get("frequency") or []]} for entry in entries]
    return sorted(found, key=lambda term: (term["standing"] != "expected", term["share"] is None, -(term["share"] or 0), term["hp"]["label"]))


def conditions_view(root, system: list[dict], structures: dict, view: dict) -> dict:
    """What the page shows of conditions: the comparison behind ``mech phenotypes``, and each condition's time course.

    ``models`` holds, for each model that has conditions, what ``phenotypes.comparison`` and ``phenotypes.summary``
    return, unchanged: the page counts nothing itself. ``runs`` holds the time course of every settable condition
    whose model is part of this system, under the condition's own settings, run length and coupling interval, so that
    its last point is what the comparison read. ``reads`` says where on the diagrams each rule's reading is taken
    (``modules.read_at``), ``genes`` which genes of the diagrams a condition sets, and ``to_build`` the expected terms
    no rule reads, in the order to show them. ``view`` is what ``system_view`` returned.
    """
    conditions = records.latest(root, "conditions")
    out = {"models": [], "runs": {}, "reads": {}, "genes": {}, "to_build": {}, "frequency_terms": {},
           "rule_groups": list(phenotypes.RULE_GROUPS), "term_groups": list(phenotypes.TERM_GROUPS),
           # A rule in one of these is shown by the model under the condition.
           "shown_groups": [name for name in phenotypes.RULE_GROUPS if name.startswith("shown_")],
           "titles": phenotypes.TITLES, "short": phenotypes.SHORT,
           "conventions": {"few_examined": phenotypes.FEW_EXAMINED, "often": phenotypes.OFTEN, "earlier": phenotypes.EARLIER},
           "totals": {"conditions": 0, "settable": 0, "shown_expected": 0, "missed": 0}}
    if not conditions:
        return out
    ids = {component["id"] for component in system}
    shape = {component["id"]: structures[records.ref(component)] for component in system}
    fluxes = {d["component"]: {f["reaction"]: f for f in d["fluxes"]} for d in records.latest(root, "definitions")}
    terms = hpo.ontology(root)
    out["frequency_terms"] = {term_id: {"label": terms[term_id]["label"], "share": list(share)} for term_id, share in hpo.FREQUENCY_TERMS.items()}
    for model in records.latest(root, "models"):
        if not any(condition["model"] == model["id"] for condition in conditions):
            continue
        found = phenotypes.comparison(root, model["id"])
        faults = [fault for entry in found for fault in phenotypes.adds_up(entry)]
        if faults:
            raise ValueError(f"the comparison of the conditions of {model['id']} does not add up: {faults}")
        in_system = set(model["components"]) <= ids
        out["models"].append({"id": model["id"], "name": model["name"], "in_system": in_system, "comparison": found, "summary": phenotypes.summary(found)})
        for entry in found:
            condition = records.read_ref(root, "conditions", entry["condition"])
            out["totals"]["conditions"] += 1
            if not entry["settable"]:
                continue
            out["totals"]["settable"] += 1
            for name in ("shown_expected", "missed"):
                out["totals"][name] += len(entry["groups"][name])
            out["to_build"][condition["id"]] = _to_build(entry["groups"]["nothing_to_read"], terms)
            if not in_system:
                continue
            run = condition["run"]
            if set(run) != {"duration_days", "interval_days"}:
                raise ValueError(f"{records.ref(condition)}: the page draws a condition's run only when it is one period with a duration and an interval, got {sorted(run)}")
            out["runs"][condition["id"]] = {"label": condition["name"], "perturbation": condition["settings"], "duration": float(run["duration_days"]),
                                            "interval": float(run["interval_days"]), "tests": [],
                                            "series": composite.trajectory(root, system, condition["settings"], float(run["duration_days"]), interval=float(run["interval_days"]))}
            out["genes"][condition["id"]] = sorted(gene for gene, quantities in view["genes"].items() if any(
                setting["component"] in shape and setting["parameter"] in modules.leaves(quantity, shape[setting["component"]]["rules"])
                for setting in condition["settings"] for quantity in quantities))
    writer = {port["name"]: component["id"] for component in system for port in component["outputs"]}
    for phenotype in records.latest(root, "phenotypes"):
        reading = phenotype.get("reading")
        named = [part["observable"] for part in (reading, *phenotypes.readings.parts(reading, "over"), *phenotypes.readings.parts(reading, "times"))] if reading \
            else [phenotype["no_rule"]["observable"]] if "observable" in phenotype["no_rule"] else []
        observables = list(dict.fromkeys(named))
        places = [modules.read_at(system, shape, fluxes, observable) for observable in observables]
        pools = [list(pool) for pool in dict.fromkeys(tuple(pool) for place in places for pool in place["pools"])]
        carried = [list(flux) for flux in dict.fromkeys(tuple(flux) for place in places for flux in place["fluxes"])]
        components = list(dict.fromkeys([*(writer[o] for o in observables if o in writer), *(c for c, _ in (*pools, *carried))]))
        out["reads"][phenotype["id"]] = {"observables": observables, "written": [o in writer for o in observables], "pools": pools, "fluxes": carried,
                                         "components": components, "modules": list(dict.fromkeys(view["module_of"][c] for c, _ in (*pools, *carried)))}
    return out


def counts(root, system: list[dict]) -> dict:
    """The numbers on the overview, from the live records alone.

    ``tests`` divides every live test (the same ones ``review.outcomes`` gives): those of the system by outcome, and
    those run against a component outside it. ``claims`` divides every live claim by whether a comparison has been
    made of it, was tried and could not be, or has not been tried.
    """
    ids = {component["id"] for component in system}
    tests, claims = records.latest(root, "tests"), records.latest(root, "claims")
    mine = [t for t in tests if {r.rpartition("@v")[0] for r in t["compares"]["model"]} <= ids]
    outcomes = {o: sum(t["outcome"] == o for t in mine) for o in ("agrees", "disagrees_unresolved", "uninformative")}
    if sum(outcomes.values()) != len(mine):
        raise ValueError(f"tests with an outcome the page does not show: {sorted({t['outcome'] for t in mine} - set(outcomes))}")
    compared = {t["compares"]["claim"].rpartition("@v")[0] for t in tests if t["outcome"] != "uninformative"}
    tried = {t["compares"]["claim"].rpartition("@v")[0] for t in tests}
    return {
        "tests": {"live": len(tests), "live_agree": sum(t["outcome"] == "agrees" for t in tests), **outcomes, "elsewhere": len(tests) - len(mine)},
        "claims": {"live": len(claims), "compared": sum(c["id"] in compared for c in claims),
                   "not_testable": sum(c["id"] in tried - compared for c in claims), "untried": sum(c["id"] not in tried for c in claims)},
        **{kind: len(records.latest(root, kind)) for kind in ("assumptions", "citations", "differences", "predictions", "passages", "work", "conditions", "phenotypes", "expectations")},
        "open_differences": sum(d["standing"] == "open" for d in records.latest(root, "differences")),
    }


def build_data(root, model_id: str | None = None) -> dict:
    root = Path(root)
    all_records = {kind: _all_versions(root, kind) for kind in FIELDS}
    components = [version for versions in all_records["components"].values() for version in versions]
    structures = drawable(root, components)
    model = _base_model(root, model_id)
    pending = {(item["kind"], item["target"]) for item in worker.pending(root)}
    commit = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    shown = model_id or worker.default_model(root)
    system = system_view(root, model, structures)
    ids = {component["id"] for component in model}
    conditions = conditions_view(root, model, structures, system)
    settable = [c for c in records.latest(root, "conditions") if c["id"] in conditions["runs"]]
    scenarios = [{**scenario, "conditions": matching_conditions(scenario["perturbation"], settable)} for scenario in _scenarios(root, model)]
    own = [c for c in records.latest(root, "components") if not c.get("alternative_to")]
    unread = [*(p for p in records.latest(root, "passages") if "split" not in p), *records.latest(root, "claims")]
    # A model that is part of this system puts the modules its own components are in to the front.
    models = [{"id": m["id"], "name": m["name"], "components": len(m["components"]), "in_system": set(m["components"]) <= ids,
               "front": [e["id"] for e in [*system["modules"], *system["rail"]] if set(e["components"]) & set(m["components"])]}
              for m in records.latest(root, "models")]
    return {
        "generated": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "commit": commit.stdout.strip() or None,
        "records": all_records,
        "model": [records.ref(component) for component in model],
        "model_id": shown,
        "model_listed": records.read(root, "models", shown)["components"] if shown else None,
        "models": models,
        "system": system,
        "homes": modules.homes(root, system["module_of"], {r["id"]: bears_on(r, own) for r in unread}),
        "counts": counts(root, model),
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
        "scenarios": scenarios,
        "conditions": conditions,
    }


def split_history(data: dict) -> tuple[dict, list[dict]]:
    """The page's data without what is superseded, and that in pieces of about ``SHARD_BYTES``.

    The page keeps the latest version of every live record, in ``records``. ``history`` says which piece holds a
    record's versions: every version of it, so that a piece read alone is enough. A test or claim that is itself
    history (folded, replaced, retired, of a superseded claim) is only there, and so are the test-by-test results of
    a regression report.
    """
    everything = data["records"]
    superseded = {i for i, versions in everything["claims"].items() if "superseded_by" in versions[-1]}
    def is_past(kind, record):
        return kind == "claims" and record["id"] in superseded or kind == "tests" and (
            any(key in record for key in ("duplicate_of", "replaced_by", "retired")) or record["compares"]["claim"].rpartition("@v")[0] in superseded)
    current = {kind: {i: [versions[-1]] for i, versions in found.items() if not is_past(kind, versions[-1])} for kind, found in everything.items()}
    # A regression report lists every test it re-ran. The page keeps its summary and which tests those were.
    current["regressions"] = {i: [{**{k: v for k, v in latest.items() if k not in ("tests", "not_dependent")}, "reran": [t["test"].rpartition("@v")[0] for t in latest["tests"]]}]
                              for i, (latest,) in current["regressions"].items()}
    pieces, index, size = [], {kind: {} for kind in everything}, SHARD_BYTES
    by_reference = ("model_source", "structure", "parameter_values")
    for kind, found in everything.items():
        for i, versions in found.items():
            if len(versions) == 1 and i in current[kind] and kind != "regressions":
                continue
            if size >= SHARD_BYTES:
                pieces.append({"records": {}, **{key: {} for key in by_reference}})
                size = 0
            index[kind][i] = len(pieces) - 1
            pieces[-1]["records"].setdefault(kind, {})[i] = versions
            size += len(json.dumps(versions, default=str))
            if kind == "components":
                for key in by_reference:
                    pieces[-1][key].update({ref: data[key][ref] for ref in map(records.ref, versions) if ref in data[key]})
    latest = {records.ref(versions[-1]) for versions in everything["components"].values()}
    kept = {key: {ref: value for ref, value in data[key].items() if ref in latest} for key in by_reference}
    return {**data, **kept, "records": current, "history": index}, pieces


def _script(value) -> str:
    return json.dumps(value, default=str, separators=(",", ":")).replace("</", "<\\/")


def build(root, out: Path, model_id: str | None = None) -> Path:
    out = Path(out)
    page, pieces = split_history(build_data(root, model_id))
    history = out.parent / f"{out.stem}-history"
    history.mkdir(parents=True, exist_ok=True)
    for old in history.glob("[0-9]*.js"):  # of an earlier build of this page
        old.unlink()
    for number, piece in enumerate(pieces):
        (history / f"{number}.js").write_text(f"HISTORY({number},{_script(piece)});\n")
    out.write_text(TEMPLATE.read_text().replace("/*DATA*/null", _script({**page, "history_folder": history.name})))
    return out
