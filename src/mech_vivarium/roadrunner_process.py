"""A process-bigraph Process that advances an SBML or Antimony model with libRoadRunner.

One class serves both the Peterson-Riggs base model and the CKD-MBD extension;
what differs between them is configuration and wiring, not code.

Ports are named by model ids:

- ``set_inputs``: ids overwritten from the store before each interval (e.g. ``GFR``).
- ``scale_inputs``: ids multiplied by the store value against their nominal value
  (the post-perturbation value at initialization). A store value of 1.0 is a no-op.
  This lets a feedback Step modulate a parameter without clobbering a gene effect
  applied to the same parameter.
- ``observe``: ids whose values are written to the store after each interval.

``multipliers`` are perturbations: ``{id: factor}`` applied once at initialization,
to a parameter or to a species' current amount, exactly as dismech-perturb does.
"""

from functools import cache
from pathlib import Path

import antimony
import roadrunner
from process_bigraph import Process


@cache
def _sbml(model_path: str, modified: int, size: int) -> str:
    # Converting Antimony to SBML is a fifth of the cost of a run and the answer never changes for
    # a file; the key carries the file's time and size in case one is edited by hand.
    antimony.clearPreviousLoads()
    if antimony.loadAntimonyString(Path(model_path).read_text()) < 0:
        raise ValueError(f"Antimony failed to load {model_path}: {antimony.getLastError()}")
    return antimony.getSBMLString(antimony.getMainModuleName())


def load_runner(model_path: str) -> roadrunner.RoadRunner:
    """Load an SBML (.xml) or Antimony (.ant) file into a fresh RoadRunner."""
    path = Path(model_path)
    if path.suffix == ".ant":
        stat = path.stat()
        return roadrunner.RoadRunner(_sbml(str(path), stat.st_mtime_ns, stat.st_size))
    return roadrunner.RoadRunner(str(path))


@cache
def model_ids(model_path: str) -> dict[str, frozenset[str]]:
    """Parameter, species and readable ids of a model, for routing and validation."""
    runner = load_runner(model_path)  # keep a reference: .model does not own the runner
    model = runner.model
    parameters = frozenset(model.getGlobalParameterIds())
    species = frozenset(model.getFloatingSpeciesIds() + model.getBoundarySpeciesIds())
    readable = parameters | species | frozenset(runner.getAssignmentRuleIds())
    return {"parameters": parameters, "species": species, "readable": readable}


EMPTY = 1e-200  # an amount below this is nothing; left alone it underflows and stalls the solver


class RoadRunnerProcess(Process):
    config_schema = {
        "model_path": "string",
        "set_inputs": "list[string]",
        "scale_inputs": "list[string]",
        "observe": "list[string]",
        "settings": "map[float]",
        "multipliers": "map[float]",
        "integrator": "map[float]",
    }

    def initialize(self, config):
        self.runner = load_runner(self.config["model_path"])
        ids = model_ids(self.config["model_path"])
        settable = ids["parameters"] | ids["species"]
        for key in (*self.config["set_inputs"], *self.config["scale_inputs"], *self.config["multipliers"], *self.config["settings"]):
            if key not in settable:
                raise KeyError(f"{key!r} is not a parameter or species of {self.config['model_path']}")
        for key in self.config["observe"]:
            if key not in ids["readable"]:
                raise KeyError(f"{key!r} is not readable from {self.config['model_path']}")

        for name, value in self.config["integrator"].items():
            setattr(self.runner.integrator, name, int(value) if name == "max_num_steps" else value)
        for key, value in self.config["settings"].items():
            self.runner[key] = value
        for key, factor in self.config["multipliers"].items():
            self.runner[key] = self.runner[key] * factor

        self.nominal = {key: float(self.runner[key]) for key in self.config["scale_inputs"]}
        self.time = 0.0

    def inputs(self):
        ports = {key: "float" for key in self.config["set_inputs"]}
        ports.update({key: "float" for key in self.config["scale_inputs"]})
        return ports

    def outputs(self):
        return {key: "overwrite[float]" for key in self.config["observe"]}

    def initial_state(self):
        return {key: float(self.runner[key]) for key in self.config["observe"]}

    def update(self, state, interval):
        for key in self.config["set_inputs"]:
            self.runner[key] = state[key]
        for key in self.config["scale_inputs"]:
            self.runner[key] = self.nominal[key] * state[key]

        end = self.time + interval
        self.runner.simulate(self.time, end, 2)
        self.time = end
        # A pool with nothing flowing in empties exponentially, and after some hundreds of time constants its amount
        # is too small for the solver to step with: it stalls. Such a pool is empty; say so. This is what happens to
        # ceruloplasmin copper with no ATP7B at all, about ten years in.
        for name in self.runner.model.getFloatingSpeciesIds():
            if 0.0 < abs(self.runner[name]) < EMPTY:
                self.runner[name] = 0.0
        return {key: float(self.runner[key]) for key in self.config["observe"]}
