"""Build process-bigraph composite documents from DisMech sources.

Inputs are the same files dismech-perturb reads:

- ``models/<id>/config.yaml``: model files, gene_effects, scenarios, coupling.
- the disorder YAML: ``computational_models[].variables`` (observable names, model
  ids, HP thresholds).

The output is a composite with two arms built from identical "normal physiology"
subtrees, ``healthy`` and ``perturbed``, plus a Step that compares them. A
scenario is a set of config overrides on the ``perturbed`` arm only.
"""

import copy
from dataclasses import dataclass
from pathlib import Path

import yaml
from process_bigraph import Composite, allocate_core

from mech_vivarium.roadrunner_process import RoadRunnerProcess, model_ids
from mech_vivarium.steps import TYPES, HillSuppressionScale, PhenotypeThresholds

SOURCES = Path(__file__).parent / "dismech_sources"
CKD_MBD_CONFIG = SOURCES / "config.yaml"
CKD_MBD_DISORDER = SOURCES / "CKD-Mineral_Bone_Disorder.yaml"

BASE = "physiology"
EXTENSION = "extension"
ARMS = ("healthy", "perturbed")


@dataclass
class DismechModel:
    config: dict
    base_path: str
    extension_path: str
    variables: dict[str, str]  # observable name -> model id (dataset_identifier)
    thresholds: list[dict]


def load_dismech_model(config_path: Path = CKD_MBD_CONFIG, disorder_path: Path = CKD_MBD_DISORDER) -> DismechModel:
    config = yaml.safe_load(config_path.read_text())
    disorder = yaml.safe_load(disorder_path.read_text())
    entry = next(m for m in disorder["computational_models"] if m.get("model_id") == config["model_id"])

    variables = {}
    thresholds = []
    for var in entry["variables"]:
        variables[var["name"]] = var["dataset_identifier"]
        for mapping in var.get("mappings_list") or []:
            if mapping.get("threshold") is None or not mapping["term"]["id"].startswith("HP:"):
                continue
            thresholds.append({
                "hp_id": mapping["term"]["id"],
                "hp_label": mapping["term"]["label"],
                "variable": var["name"],
                "direction": mapping["threshold_direction"],
                "threshold": float(mapping["threshold"]),
                "severity_scale": mapping.get("severity_scale") or [],
            })

    return DismechModel(
        config=config,
        base_path=str(config_path.parent / config["sbml_file"]),
        extension_path=str(config_path.parent / config["extension_file"]),
        variables=variables,
        thresholds=thresholds,
    )


def _observable_store(model: DismechModel, model_id: str) -> list[str]:
    """Store path for a model id: its named observable if DisMech names it, else a coupling store."""
    for name, ds_id in model.variables.items():
        if ds_id == model_id:
            return ["observables", name]
    return ["coupling", model_id]


def normal_arm(model: DismechModel, severity_dial: float) -> dict:
    """The normal-physiology subtree: base + extension coupled through shared stores."""
    coupling = model.config["coupling"]
    dt = float(coupling["dt_hours"])
    base_ids = model_ids(model.base_path)["readable"]
    ext_ids = model_ids(model.extension_path)["readable"]
    feedback = list((coupling.get("feedback") or {}).values())

    # Each observable is written by whichever model defines it; base wins ties, as in dismech-perturb.
    base_observe = {ds_id: ["observables", name] for name, ds_id in model.variables.items() if ds_id in base_ids}
    ext_observe = {ds_id: ["observables", name] for name, ds_id in model.variables.items()
                   if ds_id in ext_ids and ds_id not in base_ids}
    # Shared stores replace the imperative base_to_extension copy loop: the base
    # writes ECCPhos to a store, the extension's ECCPhos_ext port reads it.
    for base_var in coupling["base_to_extension"]:
        base_observe.setdefault(base_var, _observable_store(model, base_var))
    ext_inputs = {ext_var: _observable_store(model, base_var)
                  for base_var, ext_var in coupling["base_to_extension"].items()}
    ext_inputs[coupling["gfr_ext_parameter"]] = ["parameters", "severity_dial"]
    for rule in feedback:
        ext_observe.setdefault(rule["source"], _observable_store(model, rule["source"]))

    base_scale_inputs = {rule["target_parameter"]: ["parameters", f"{rule['target_parameter']}_scale"] for rule in feedback}

    arm = {
        "parameters": {"severity_dial": severity_dial, **{path[1]: 1.0 for path in base_scale_inputs.values()}},
        BASE: {
            "_type": "process",
            "address": "local:RoadRunnerProcess",
            "interval": dt,
            "config": {
                "model_path": model.base_path,
                "set_inputs": [coupling["gfr_parameter"]],
                "scale_inputs": list(base_scale_inputs),
                "observe": list(base_observe),
                "multipliers": {},
                "integrator": {
                    "absolute_tolerance": float(coupling.get("abs_tol", 1e-12)),
                    "relative_tolerance": float(coupling.get("rel_tol", 1e-8)),
                    "max_num_steps": float(coupling.get("max_num_steps", 100000)),
                },
            },
            "inputs": {coupling["gfr_parameter"]: ["parameters", "severity_dial"], **base_scale_inputs},
            "outputs": base_observe,
        },
        EXTENSION: {
            "_type": "process",
            "address": "local:RoadRunnerProcess",
            "interval": dt,
            "config": {
                "model_path": model.extension_path,
                "set_inputs": list(ext_inputs),
                "scale_inputs": [],
                "observe": list(ext_observe),
                "multipliers": {},
                "integrator": {},
            },
            "inputs": ext_inputs,
            "outputs": ext_observe,
        },
    }
    for name, rule in (coupling.get("feedback") or {}).items():
        arm[name] = {
            "_type": "step",
            "address": "local:HillSuppressionScale",
            "config": {"k_half": float(rule["k_half"]), "hill_coefficient": float(rule["hill_coefficient"])},
            "inputs": {"signal": _observable_store(model, rule["source"])},
            "outputs": {"scale": base_scale_inputs[rule["target_parameter"]]},
        }
    return arm


def normal_document(model: DismechModel) -> dict:
    """Two identical healthy arms and the phenotype Step comparing them."""
    baseline = float(model.config["coupling"].get("baseline_gfr", 6.0))
    return {
        **{arm: normal_arm(model, baseline) for arm in ARMS},
        "phenotypes": [],
        "phenotype_readout": {
            "_type": "step",
            "address": "local:PhenotypeThresholds",
            "config": {"thresholds": model.thresholds},
            "inputs": {"healthy": ["healthy", "observables"], "perturbed": ["perturbed", "observables"]},
            "outputs": {"phenotypes": ["phenotypes"]},
        },
    }


def scenario_overrides(model: DismechModel, scenario: dict) -> list[tuple[list[str], object]]:
    """Translate a config.yaml scenario into (path, value) overrides on the perturbed arm."""
    base_params = model_ids(model.base_path)["parameters"]
    ext_params = model_ids(model.extension_path)["parameters"]
    overrides: list[tuple[list[str], object]] = []
    if "gfr" in scenario:
        overrides.append((["perturbed", "parameters", "severity_dial"], float(scenario["gfr"])))
    if scenario.get("gene"):
        effect = model.config["gene_effects"][scenario["gene"]]
        target = effect.get("parameter") or effect["species"]
        process = EXTENSION if effect.get("in_extension") else BASE
        overrides.append((["perturbed", process, "config", "multipliers", target], float(effect[scenario["effect"]])))
    for param, factor in (scenario.get("param_overrides") or {}).items():
        if param in base_params:
            process = BASE
        elif param in ext_params:
            process = EXTENSION
        else:
            raise KeyError(f"param_override {param!r} is in neither model")
        overrides.append((["perturbed", process, "config", "multipliers", param], float(factor)))
    return overrides


def apply_overrides(document: dict, overrides: list[tuple[list[str], object]]) -> dict:
    document = copy.deepcopy(document)
    for path, value in overrides:
        node = document
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
    return document


def scenario_document(model: DismechModel, name: str) -> dict:
    return apply_overrides(normal_document(model), scenario_overrides(model, model.config["scenarios"][name]))


def make_core():
    core = allocate_core()
    core.register_types(TYPES)
    core.register_link("RoadRunnerProcess", RoadRunnerProcess)
    core.register_link("HillSuppressionScale", HillSuppressionScale)
    core.register_link("PhenotypeThresholds", PhenotypeThresholds)
    return core


def run_document(model: DismechModel, document: dict) -> dict:
    """Run for dismech-perturb's horizon: whole coupling intervals within duration_hours."""
    coupling = model.config["coupling"]
    n_steps = int(coupling["duration_hours"] / coupling["dt_hours"])
    composite = Composite({"state": document}, core=make_core())
    composite.run(n_steps * float(coupling["dt_hours"]))
    state = composite.state
    return {
        "healthy": dict(state["healthy"]["observables"]),
        "perturbed": dict(state["perturbed"]["observables"]),
        "phenotypes": list(state["phenotypes"]),
    }
