"""Fit the uptake rate of the fast tissue space of the liver and plasma component to the PET study of healthy people.

Run from the repository root:  uv run python examples/copper/fits/tissue_space.py [options]

What is fitted: k_space_in of copper-hepatic-systemic (its latest version, or the component named with --component),
with the starting amount of the space following from it so that the healthy state is kept. Everything else in the
model is held, the three slower tissue rates included. k_space_out is not fitted: it is 0.72 per minute, the k2 that
PET's kinetic analysis gives for skeletal muscle in healthy controls (Table 3 of PMID:37886434).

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

The fit is started from several places and the best is kept; the starts and where each ends are printed. A run with
--all-five takes about ten minutes.
"""

import math
import sys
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
STARTS = {1: [(590,), (200,), (1200,), (50,)],
          2: [(590, 1037), (1100, 1037), (2000, 500), (300, 300), (3000, 5000)],
          5: [(590, 1037, 148, 50, 56), (1100, 1037, 100, 36, 57), (3000, 4700, 150, 108, 58), (600, 200, 100, 30, 56)]}


def curve(model_file, rates, times):
    """Label in blood, liver, bile and the tissue pools at each time, for one set of rates.

    ``rates`` maps parameter names to values; those not named keep the model's. The pools that the changed rates
    feed start where the healthy state puts them."""
    runner = load_runner(model_file)
    fast, deep = runner["Cu_plasma_fast"], runner["Cu_tissue_deep"]
    for name, value in rates.items():
        runner[name] = float(value)
    runner["k_deep_out"] = runner["k_deep_in"] * fast / deep
    runner["Cu_tissue"] = runner["k_tissue_in"] * fast / runner["k_tissue_out"]
    runner["Cu_tissue_space"] = runner["k_space_in"] * fast / runner["k_space_out"]
    runner["tracer_iv"] = 1.0
    out, start = {}, 0.0
    for minutes in sorted(times):
        runner.simulate(start, minutes / 1440, 2)
        start = minutes / 1440
        out[minutes] = {"blood": runner["label_plasma"], "liver": runner["label_hepatocyte"], "gut": runner["label_bile"],
                        "tissue": runner["label_tissue_space"] + runner["label_tissue"] + runner["label_tissue_deep"]}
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
    for start in STARTS[len(names)]:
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
    names = ("k_space_in", "k_space_out", *SLOW) if "--all-five" in sys.argv else ("k_space_in", "k_space_out") if "--free-return" in sys.argv else ("k_space_in",)
    with_tenth = "--without-tenth" not in sys.argv
    print(f"fitting {', '.join(names)} {'with' if with_tenth else 'without'} the {TENTH_AT_MINUTES}-minute point")
    cost, best, _ = fit(model_file, names, with_tenth)
    show("fitted", model_file, {**now, **dict(zip(names, best))})
