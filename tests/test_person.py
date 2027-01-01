"""The person as a setting: body size and age of the stored person component, read from the live library.

Nothing here writes to the record store: the person's model file is loaded and read.
"""

from pathlib import Path

import pytest

from mech_vivarium import composite, records
from mech_vivarium.roadrunner_process import load_runner

LIBRARY = Path(__file__).parent.parent / "library"
RELATIVE = ("plasma_volume_body", "liver_mass_factor", "brain_mass_factor", "Cp_development", "plasma_volume_factor", "Cp_synthesis_factor")


def person(**settings) -> dict[str, float]:
    """The person's outputs with the given settings, read at once: the sizes follow from the settings with no delay."""
    component = records.read(LIBRARY, "components", "copper-oestrogen-status")
    runner = load_runner(str(composite.model_path(LIBRARY, component)))
    for name, value in settings.items():
        runner[name] = value
    return {port["name"]: float(runner[port["name"]]) for port in component["outputs"]}


def test_the_person_as_written_is_the_man_the_other_components_are_written_for():
    # Exactly 1, not nearly: every stored test was run with these factors absent.
    written = person()
    assert {name: written[name] for name in RELATIVE} == {name: 1.0 for name in RELATIVE}
    assert written["brain_mass_grams"] == 1400.0


def test_concentration_components_do_not_move_for_the_person_as_written():
    for component_id, outputs in (("copper-plasma-concentrations", ("Cu_serum", "Cp_serum", "Cu_serum_NCC")),
                                  ("copper-tissue-concentrations", ("Cu_liver_dry", "Cu_brain_wet", "Cu_urine_24h", "Cu_bile_24h"))):
        versions = records.versions(LIBRARY, "components", component_id)
        now, before = (load_runner(str(composite.model_path(LIBRARY, records.read(LIBRARY, "components", component_id, version))))
                       for version in (versions[-1], versions[-2]))
        assert {name: float(now[name]) for name in outputs} == {name: float(before[name]) for name in outputs}


def test_plasma_volume_follows_sex_and_body_surface_in_an_adult():
    man, woman = person(body_weight=75.5, height=176), person(body_weight=65.0, height=162, female=1)
    assert man["plasma_volume_litres"] == pytest.approx(1.578 * man["body_surface_area"])
    assert woman["plasma_volume_litres"] == pytest.approx(1.395 * woman["body_surface_area"])
    assert woman["plasma_volume_body"] < 1 < man["plasma_volume_body"]


def test_a_child_has_plasma_volume_by_weight_and_a_newborn_little_ceruloplasmin_transcription():
    newborn = person(body_weight=3.3, height=50, age_years=0)
    assert newborn["plasma_volume_litres"] == pytest.approx(0.0523 * 3.3)
    assert newborn["Cp_development"] == pytest.approx(0.28)
    assert newborn["brain_mass_factor"] == pytest.approx(0.2)
    assert person(age_years=1.0)["Cp_development"] == pytest.approx(1.0, abs=0.002)


def test_body_size_alone_changes_no_concentration_while_pools_are_the_reference_adults():
    for component_id, sizes, outputs in (
            ("copper-plasma-concentrations", {"plasma_volume_body": 0.14}, ("Cu_serum", "Cp_serum")),
            ("copper-tissue-concentrations", {"liver_mass_factor": 0.15, "brain_mass_factor": 0.37, "plasma_volume_body": 0.14}, ("Cu_liver_dry", "Cu_brain_wet"))):
        path = str(composite.model_path(LIBRARY, records.read(LIBRARY, "components", component_id)))
        written, small = load_runner(path), load_runner(path)
        for name, value in sizes.items():
            small[name] = value
        for name in outputs:
            assert float(small[name]) == pytest.approx(float(written[name]))
        if component_id == "copper-tissue-concentrations":
            # An amount in a day is smaller in a smaller body.
            assert float(small["Cu_urine_24h"]) == pytest.approx(0.14 * float(written["Cu_urine_24h"]))
            assert float(small["Cu_bile_24h"]) == pytest.approx(0.15 * float(written["Cu_bile_24h"]))
