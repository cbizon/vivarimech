from mech_vivarium.steps import evaluate_thresholds, severity

BMD = {
    "hp_id": "HP:0004349",
    "hp_label": "Reduced bone mineral density",
    "variable": "BMD",
    "direction": "below",
    "threshold": 0.85,
    "severity_scale": [
        {"threshold": 0.85, "name": "mild"},
        {"threshold": 0.70, "name": "moderate"},
        {"threshold": 0.50, "name": "severe"},
    ],
}
CALCIFICATION = {
    "hp_id": "HP:0003207",
    "hp_label": "Arterial calcification",
    "variable": "VascCa",
    "direction": "above",
    "threshold": 50.0,
    "severity_scale": [
        {"threshold": 50, "name": "mild"},
        {"threshold": 150, "name": "moderate"},
        {"threshold": 300, "name": "severe"},
    ],
}


def test_below_thresholds_use_ratio_to_healthy():
    calls = evaluate_thresholds([BMD], {"BMD": 100.0}, {"BMD": 60.0})
    assert calls == [{
        "hp_id": "HP:0004349",
        "hp_label": "Reduced bone mineral density",
        "severity": "moderate",
        "value_description": "0.60x baseline",
    }]
    assert evaluate_thresholds([BMD], {"BMD": 100.0}, {"BMD": 90.0}) == []


def test_above_thresholds_use_absolute_value():
    calls = evaluate_thresholds([CALCIFICATION], {"VascCa": 1000.0}, {"VascCa": 200.0})
    assert [(c["severity"], c["value_description"]) for c in calls] == [("moderate", "200.0")]
    assert evaluate_thresholds([CALCIFICATION], {"VascCa": 0.0}, {"VascCa": 49.0}) == []


def test_severity_picks_most_severe_tier():
    assert severity(0.4, BMD["severity_scale"], "below") == "severe"
    assert severity(350, CALCIFICATION["severity_scale"], "above") == "severe"
    assert severity(1.0, [], "below") == "unknown"
