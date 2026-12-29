"""Fit the uptake rate of the fast tissue space of the liver and plasma component to the PET study of healthy people.

Run from the repository root:  uv run python examples/copper/fits/tissue_space.py [options]

What is fitted: k_space_in of copper-hepatic-systemic (its latest version, or the component named with --component),
with the starting amount of the space following from it so that the healthy state is kept. Everything else in the
model is held, the three slower tissue rates included. k_space_out is not fitted: it is 0.72 per minute, borrowed from
the k2 that PET's kinetic analysis gives for skeletal muscle in healthy controls (Table 3 of PMID:37886434). The space
is not identified with skeletal muscle (see below), so that rate is a convention and not a measurement of this pool.

What it is fitted to: thirteen points in healthy people, each with the same weight, each judged by the log of the
model's value over the measured one. Twelve are from Table 2 of PMID:37886434, eight controls after an intravenous
bolus: blood and liver 64Cu as a fraction of the dose at 2 minutes, 10 minutes, 90 minutes, 6 hours and 20 hours, and
label in the gut (colon and gallbladder together) at 6 and 20 hours. The thirteenth is plasma label at a tenth of the
dose at 22 minutes (PMID:5548560, three normal adults; the paper does not say whether its "initial" radioactivity is
the dose). These are the points of tissue_rates.py with its 2-minute points put in.

Options, each showing what one choice does:
  --without-tenth   leave the 22-minute point out
  --free-return     fit k_space_out as well
  --all-five        fit k_space_out and the three slower tissue rates as well
  --pet-rates       no fit: show the model with PET's muscle K1 and k2 as measured (1109 and 1037 per day)
  --in-series       fit all five rates with the hour-scale pool fed from the space and not from plasma, as PET's
                    two-compartment model of muscle has it; the model text is rewired for the run only
  --component ID    read this component's model text

What the runs show, so that a reader need not rerun them to know:
- k_space_in alone: three of four starts end at 589, sum of squares 0.188 over the thirteen points, against 0.373
  with no space (k_space_in at 0); the start at 50 stalls at 133. Blood and liver at 2 minutes decide the value:
  without the 22-minute point the fit gives 623.
- with k_space_out free the fit prefers a faster return (2900 per day and up) for a sum of squares of 0.163 to 0.166;
  the two rates are then not fixed singly, only their ratio, 0.54 to 0.60. The space is close to being in step with
  plasma from the first minute, so the points say how much it holds and not how fast it fills.
- with all five rates free the three slower rates end at 139 to 143, 44 to 46 and 57 per day, where they are 148, 50
  and 56, and the sum of squares is 0.160 to 0.163: adding the space does not ask for them to be set again.
- with PET's muscle rates as measured the space holds 1.07 of what plasma holds and takes too much: blood is 0.35 of
  the dose at 2 minutes against 0.425 and the liver 0.18 at 10 minutes against 0.25; sum of squares 0.288.
- the three slower rates free with the space held at 590 and 1037 is tissue_rates.py --with-two-minutes
  --with-tenth-only (the same thirteen points): all six starts end at 138 to 139, 45 to 46 and 57, sum of squares
  0.185 against 0.188 for the adopted 148, 50 and 56.
- --in-series, all five rates free with the hour-scale pool behind the space: sum of squares 0.160 to 0.161, the same
  as side by side. The space again holds 0.56 to 0.60 of what plasma holds; the pool behind it is fed at 245 to 261
  per day of the space and returns at 46 to 49. Blood and liver label cannot tell the two orders apart.
- the space is not identified with skeletal muscle. Measured muscle holds 0.335 of the dose at 2 minutes and 0.477 at 10; the space
  holds 0.242 and then 0.136, falling with plasma. The space and the hour-scale pool together (0.360, 0.437, 0.189 at
  2, 10 and 90 minutes) follow measured muscle (0.335, 0.477, 0.179) and then empty where muscle keeps 0.17 to 20
  hours. Every run prints this comparison; it is not fitted.

The fit is started from several places and the best is kept; the starts and where each ends are printed. A run with
--all-five takes about ten minutes.
"""

import math
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from mech_vivarium import composite, records
from mech_vivarium.composite import load_runner
from tissue_rates import BLOOD, GUT, LIVER, TENTH_AT_MINUTES, TWO_MINUTES

ROOT = Path("library")
BLOOD = {2: TWO_MINUTES["blood"], **BLOOD}
LIVER = {2: TWO_MINUTES["liver"], **LIVER}
SLOW = ("k_tissue_in", "k_tissue_out", "k_deep_in")
# PET's K1 for skeletal muscle in controls, 0.14 mL of blood per mL of muscle per minute, over 30 L of muscle (the
# paper's figure), as a rate on 3 L of plasma at a haematocrit of 0.45 (assumed, as for k_hepatic_uptake); and its k2.
PET_K1_PER_DAY = 0.14 * 30000 * 1440 * 0.55 / 3000
PET_K2_PER_DAY = 0.72 * 1440
# Skeletal muscle 64Cu in the same controls, fraction of the dose (Table 2 of PMID:37886434). Not fitted: printed beside
# what the space and the hour-scale pool hold together, which is what a muscle with two compartments would be.
MUSCLE = {2: 0.3353, 10: 0.4765, 90: 0.1789, 360: 0.1758, 1200: 0.1675}
# The four reactions that feed and empty the hour-scale pool, and what they become when it sits behind the space.
REWIRED = {
    "tissue_uptake: Cu_plasma_fast -> Cu_tissue; k_tissue_in * Cu_plasma_fast;": "tissue_uptake: Cu_tissue_space -> Cu_tissue; k_tissue_in * Cu_tissue_space;",
    "tissue_return: Cu_tissue -> Cu_plasma_fast; k_tissue_out * Cu_tissue;": "tissue_return: Cu_tissue -> Cu_tissue_space; k_tissue_out * Cu_tissue;",
    "label_tissue_uptake: label_plasma_fast -> label_tissue; k_tissue_in * label_plasma_fast;": "label_tissue_uptake: label_tissue_space -> label_tissue; k_tissue_in * label_tissue_space;",
    "label_tissue_return: label_tissue -> label_plasma_fast; k_tissue_out * label_tissue;": "label_tissue_return: label_tissue -> label_tissue_space; k_tissue_out * label_tissue;",
}
IN_SERIES = False
STARTS = {1: [(590,), (200,), (1200,), (50,)],
          2: [(590, 1037), (1100, 1037), (2000, 500), (300, 300), (3000, 5000)],
          5: [(590, 1037, 148, 50, 56), (1100, 1037, 100, 36, 57), (3000, 4700, 150, 108, 58), (600, 200, 100, 30, 56)]}
SERIES_STARTS = [(1109, 1037, 23, 7.8, 56), (1109, 1037, 60, 78, 57), (3000, 4700, 150, 108, 58), (600, 200, 100, 30, 56)]


def rewired(text):
    """The model text with the hour-scale tissue pool fed from the space and returning to it."""
    for parallel, series in REWIRED.items():
        if text.count(parallel) != 1:
            raise ValueError(f"the model text does not have exactly one of: {parallel}")
        text = text.replace(parallel, series)
    return text


def curve(model_file, rates, times):
    """Label in blood, liver, bile and the tissue pools at each time, for one set of rates.

    ``rates`` maps parameter names to values; those not named keep the model's. The pools that the changed rates
    feed start where the healthy state puts them."""
    runner = load_runner(model_file)
    fast, deep = runner["Cu_plasma_fast"], runner["Cu_tissue_deep"]
    for name, value in rates.items():
        runner[name] = float(value)
    runner["k_deep_out"] = runner["k_deep_in"] * fast / deep
    runner["Cu_tissue_space"] = runner["k_space_in"] * fast / runner["k_space_out"]
    runner["Cu_tissue"] = runner["k_tissue_in"] * (runner["Cu_tissue_space"] if IN_SERIES else fast) / runner["k_tissue_out"]
    runner["tracer_iv"] = 1.0
    out, start = {}, 0.0
    for minutes in sorted(times):
        runner.simulate(start, minutes / 1440, 2)
        start = minutes / 1440
        out[minutes] = {"blood": runner["label_plasma"], "liver": runner["label_hepatocyte"], "gut": runner["label_bile"],
                        "tissue": runner["label_tissue_space"] + runner["label_tissue"] + runner["label_tissue_deep"],
                        "space": runner["label_tissue_space"], "space_and_pool": runner["label_tissue_space"] + runner["label_tissue"]}
    return out


def misfits(model_file, rates, with_tenth):
    c = curve(model_file, rates, {*BLOOD, *LIVER, *GUT, TENTH_AT_MINUTES})
    out = [math.log(c[t]["blood"] / v) for t, v in BLOOD.items()] + [math.log(c[t]["liver"] / v) for t, v in LIVER.items()]
    out += [math.log(c[t]["gut"] / v) for t, v in GUT.items()]
    if with_tenth:
        out.append(math.log(c[TENTH_AT_MINUTES]["blood"] / 0.10))
    return out


def fit(model_file, names, with_tenth):
    found = []
    for start in (SERIES_STARTS if IN_SERIES else STARTS[len(names)]):
        result = least_squares(lambda logs: misfits(model_file, dict(zip(names, np.exp(logs))), with_tenth), np.log(start), xtol=1e-9, ftol=1e-9)
        found.append((float(result.cost) * 2, [float(x) for x in np.exp(result.x)], start))
        print(f"  from {start}: sum of squares {found[-1][0]:.5f} at {[round(x, 1) for x in found[-1][1]]}")
    return min(found)


def time_to_a_tenth(model_file, rates):
    c = curve(model_file, rates, range(10, 91))
    return next(minutes for minutes in range(10, 91) if c[minutes]["blood"] <= 0.10)


def show(name, model_file, rates):
    c = curve(model_file, rates, {*BLOOD, *LIVER})
    print(f"{name}: " + ", ".join(f"{k} {v:.1f}" for k, v in rates.items()))
    print("   blood   " + "  ".join(f"{t} min {c[t]['blood']:.3f} ({v})" for t, v in BLOOD.items()))
    print("   liver   " + "  ".join(f"{t} min {c[t]['liver']:.3f} ({v})" for t, v in LIVER.items()))
    print("   tissue  " + "  ".join(f"{t} min {c[t]['tissue']:.3f}" for t in BLOOD))
    print("   space   " + "  ".join(f"{t} min {c[t]['space']:.3f}" for t in BLOOD))
    print("   space and hour-scale pool, with measured muscle in brackets (not fitted)  " + "  ".join(f"{t} min {c[t]['space_and_pool']:.3f} ({v})" for t, v in MUSCLE.items()))
    print(f"   plasma label falls to a tenth of the dose at {time_to_a_tenth(model_file, rates)} minutes ({TENTH_AT_MINUTES} measured)")
    for flag in (False, True):
        print(f"   sum of squares {'with' if flag else 'without'} the {TENTH_AT_MINUTES}-minute point: {sum(x * x for x in misfits(model_file, rates, flag)):.5f}")


if __name__ == "__main__":
    component_id = sys.argv[sys.argv.index("--component") + 1] if "--component" in sys.argv else "copper-hepatic-systemic"
    component = records.read(ROOT, "components", component_id)
    model_file = str(composite.model_path(ROOT, component))
    now = {name: composite.parameter_value(ROOT, component, name) for name in ("k_space_in", "k_space_out", *SLOW)}
    show(f"as in {records.ref(component)}", model_file, now)
    show("with no space", model_file, {**now, "k_space_in": 1e-9})
    if "--pet-rates" in sys.argv:
        show("with PET's muscle K1 and k2 as measured", model_file, {**now, "k_space_in": PET_K1_PER_DAY, "k_space_out": PET_K2_PER_DAY})
        sys.exit(0)
    if "--in-series" in sys.argv:
        IN_SERIES = True
        with tempfile.TemporaryDirectory() as directory:
            model_file = str(Path(directory) / "in_series.ant")
            Path(model_file).write_text(rewired(composite.model_text(ROOT, component)))
            print("fitting all five rates with the hour-scale pool behind the space, with the 22-minute point")
            cost, best, _ = fit(model_file, ("k_space_in", "k_space_out", *SLOW), True)
            show("fitted, in series", model_file, dict(zip(("k_space_in", "k_space_out", *SLOW), best)))
        sys.exit(0)
    names = ("k_space_in", "k_space_out", *SLOW) if "--all-five" in sys.argv else ("k_space_in", "k_space_out") if "--free-return" in sys.argv else ("k_space_in",)
    with_tenth = "--without-tenth" not in sys.argv
    print(f"fitting {', '.join(names)} {'with' if with_tenth else 'without'} the {TENTH_AT_MINUTES}-minute point")
    cost, best, _ = fit(model_file, names, with_tenth)
    show("fitted", model_file, {**now, **dict(zip(names, best))})
