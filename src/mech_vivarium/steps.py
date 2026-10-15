"""Steps: the extension-to-base feedback and the HP phenotype readout."""

from process_bigraph import Step

# A ModelVariableDescriptor mapping with an HP term and threshold, as a bigraph-schema type.
TYPES = {
    "severity_tier": {"threshold": "float", "name": "string"},
    "phenotype_threshold": {
        "hp_id": "string",
        "hp_label": "string",
        "variable": "string",
        "direction": "string",
        "threshold": "float",
        "severity_scale": "list[severity_tier]",
    },
}


class HillSuppressionScale(Step):
    """Scale factor for a parameter suppressed by a Hill function of a signal.

    Reproduces dismech-perturb's ``FeedbackRule``:
    ``target = nominal / max(1 / (1 + (signal / k_half) ** n), 0.01)``.
    The Step emits only the factor; the owning Process multiplies its nominal value.
    """

    config_schema = {
        "k_half": "float",
        "hill_coefficient": "float",
    }

    def inputs(self):
        return {"signal": "float"}

    def outputs(self):
        return {"scale": "overwrite[float]"}

    def update(self, state):
        ratio = state["signal"] / self.config["k_half"]
        suppression = 1 / (1 + ratio ** self.config["hill_coefficient"])
        return {"scale": 1 / max(suppression, 0.01)}


def severity(value: float, scale: list[dict], direction: str) -> str:
    """Most severe tier the value crosses; same rule as dismech-perturb."""
    if not scale:
        return "unknown"
    tiers = sorted((float(tier["threshold"]), tier["name"]) for tier in scale)
    if direction == "below":
        for threshold, name in tiers:
            if value < threshold:
                return name
    else:
        for threshold, name in reversed(tiers):
            if value > threshold:
                return name
    return "unknown"


def evaluate_thresholds(thresholds: list[dict], healthy: dict, perturbed: dict) -> list[dict]:
    """Apply ModelVariableDescriptor thresholds.

    ``below`` thresholds compare the perturbed/healthy ratio; ``above`` thresholds
    compare the perturbed absolute value. This mirrors dismech-perturb, including
    its asymmetry between the two directions.
    """
    calls = []
    for spec in thresholds:
        value = perturbed[spec["variable"]]
        if spec["direction"] == "below":
            reference = healthy[spec["variable"]]
            ratio = value / reference if reference != 0 else 1.0
            if ratio < spec["threshold"]:
                calls.append({
                    "hp_id": spec["hp_id"],
                    "hp_label": spec["hp_label"],
                    "severity": severity(ratio, spec["severity_scale"], "below"),
                    "value_description": f"{ratio:.2f}x baseline",
                })
        elif spec["direction"] == "above":
            if value > spec["threshold"]:
                calls.append({
                    "hp_id": spec["hp_id"],
                    "hp_label": spec["hp_label"],
                    "severity": severity(value, spec["severity_scale"], "above"),
                    "value_description": f"{value:.1f}",
                })
        else:
            raise ValueError(f"Unknown threshold direction {spec['direction']!r} for {spec['hp_id']}")
    return calls


class PhenotypeThresholds(Step):
    """Emit HP phenotypes with severity by comparing a perturbed arm to a healthy arm."""

    config_schema = {"thresholds": "list[phenotype_threshold]"}

    def inputs(self):
        return {"healthy": "map[float]", "perturbed": "map[float]"}

    def outputs(self):
        return {"phenotypes": "overwrite[list[map[string]]]"}

    def update(self, state):
        return {"phenotypes": evaluate_thresholds(self.config["thresholds"], state["healthy"], state["perturbed"])}
