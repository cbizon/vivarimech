"""Fit the three tissue exchange rates of the liver and plasma component to the PET study of healthy people.

Run from the repository root:  uv run python examples/copper/fits/tissue_rates.py [--with-two-minutes]

What is fitted: k_tissue_in, k_tissue_out and k_deep_in of copper-hepatic-systemic (its latest version), with
k_deep_out and the starting amount of the fast tissue pool following from them so that the healthy state is kept.
Everything else in the model is held.

What it is fitted to: blood and liver 64Cu as a fraction of the dose in eight healthy controls after an intravenous
bolus, at 10 minutes, 90 minutes, 6 hours and 20 hours, and label in the gut (colon and gallbladder together) at 6 and
20 hours, all from Table 2 of PMID:37886434. Every point has the same weight. The misfit of a point is the log of the
model's value over the measured one, so that a point is judged by its ratio and not by its size.

The 2-minute points are left out by default: tissue takes label faster in the first two minutes than this structure
can, and a fit that includes them trades every later point for a small gain there. --with-two-minutes puts them in, at
the same weight, to show what that does.

--with-other-studies adds two measurements from other studies of healthy people, each as one more point: the liver at
6 hours and the time for plasma label to fall to a tenth. --with-tenth-only and --with-liver-only add one of them.

What the runs show, so that a reader need not rerun them to know:
- on the PET points alone the best found is near 176, 91 and 57, but the starts do not all reach it (the optimiser
  stalls in a shallow valley), and only k_deep_in is tightly fixed;
- the time to a tenth is what decides the adopted rates: with it alone added the fit goes to about 150, 53 and 57, and
  with the second study's liver value alone added it stays near the PET-only answer. That measurement is from three
  normal adults, and its paper does not say whether "initial" means the dose (PMID:5548560);
- with the 2-minute points included the fit reaches them (blood 0.405 against 0.425) at about 650 and 396, and pays
  with the liver at 10 minutes.

The fit is started from several places and the best is kept; the starts and where each ends are printed.

Since liver v42 the model also has a fast tissue space (k_space_in, k_space_out; its fit is tissue_space.py). The
results above are those of the model before the space was added, when the three rates here were adopted; the script
reads the latest model text, so run now it fits them with the space in place and gives different numbers:
- with --with-other-studies no start ends below the adopted rates, which score 0.166 on those twelve points; the best
  of the six starts stops at 0.172 near 105, 36 and 56, and the others stall higher;
- on the PET points alone the best start ends near 137, 95 and 58, sum of squares 0.099, against 0.133 for the adopted
  rates;
- with --with-two-minutes every start ends near 188, 144 and 57.5, sum of squares 0.132 against 0.167 for the adopted
  rates, and the 2-minute points are met without the 650 and 396 they asked for before.
So the PET points still pull the two faster rates up and the time to a tenth still holds them down, as before the
space. The three rates were not set again when the space was added: tissue_space.py with --all-five lets them move
with the space's rates, and they end at 139 to 143, 44 to 46 and 57.
"""

import math
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

from mech_vivarium import composite, records
from mech_vivarium.composite import load_runner

ROOT = Path("library")
COMPONENT = "copper-hepatic-systemic"
# minutes after the dose -> fraction of the dose, healthy controls, Table 2 of PMID:37886434
BLOOD = {10: 0.2124, 90: 0.0431, 360: 0.0360, 1200: 0.0404}
LIVER = {10: 0.2522, 90: 0.4215, 360: 0.4458, 1200: 0.3924}
GUT = {360: 0.0378 + 0.0143, 1200: 0.0584 + 0.0118}  # colon plus gallbladder
TWO_MINUTES = {"blood": 0.4249, "liver": 0.1286}
# Two measurements from other studies of healthy people that bear on the same rates:
# the liver held 47% of an intravenous dose at 6 hours (PMID:32556736), and plasma label fell to a tenth of the dose
# at 22 minutes (the series cited on k_hepatic_uptake).
OTHER_LIVER_6H = 0.47
TENTH_AT_MINUTES = 22
STARTS = [(150, 55, 48), (173, 84, 54), (91.8, 29.7, 42.9), (500, 290, 53), (60, 20, 30), (300, 100, 70)]


def curve(rates, times):
    """Label in blood, liver and bile at each time, for one set of rates, from the latest model text."""
    k_in, k_out, k_deep = (float(x) for x in rates)
    component = records.read(ROOT, "components", COMPONENT)
    runner = load_runner(str(composite.model_path(ROOT, component)))
    fast, deep = runner["Cu_plasma_fast"], runner["Cu_tissue_deep"]
    runner["k_tissue_in"], runner["k_tissue_out"], runner["k_deep_in"] = k_in, k_out, k_deep
    runner["k_deep_out"] = k_deep * fast / deep
    runner["Cu_tissue"] = k_in * fast / k_out
    runner["tracer_iv"] = 1.0
    out, start = {}, 0.0
    for minutes in sorted(times):
        runner.simulate(start, minutes / 1440, 2)
        start = minutes / 1440
        out[minutes] = {"blood": runner["label_plasma_fast"] + runner["label_plasma_slow"] + runner["label_plasma_Cp"],
                        "liver": runner["label_liver_fast"] + runner["label_hep_exchange"] + runner["label_hep_store"],
                        "gut": runner["label_bile"]}
    return out


def misfits(log_rates, with_two_minutes, with_other_studies=False):
    times = {*BLOOD, *LIVER, *GUT, *([2] if with_two_minutes else []), *([TENTH_AT_MINUTES] if with_other_studies else [])}
    c = curve(np.exp(log_rates), times)
    out = [math.log(c[t]["blood"] / v) for t, v in BLOOD.items()] + [math.log(c[t]["liver"] / v) for t, v in LIVER.items()]
    out += [math.log(c[t]["gut"] / v) for t, v in GUT.items()]
    if with_two_minutes:
        out += [math.log(c[2][k] / v) for k, v in TWO_MINUTES.items()]
    if with_other_studies in (True, "liver"):
        out.append(math.log(c[360]["liver"] / OTHER_LIVER_6H))
    if with_other_studies in (True, "tenth"):
        out.append(math.log(c[TENTH_AT_MINUTES]["blood"] / 0.10))
    return out


def fit(with_two_minutes, with_other_studies=False):
    found = []
    for start in STARTS:
        result = least_squares(misfits, np.log(start), args=(with_two_minutes, with_other_studies), bounds=(np.log([5, 1, 3]), np.log([5000, 5000, 500])), x_scale=1.0, xtol=1e-10, ftol=1e-10)
        found.append((float(result.cost) * 2, [float(x) for x in np.exp(result.x)], start))
        print(f"  from {start}: sum of squares {found[-1][0]:.5f} at {[round(x, 1) for x in found[-1][1]]}")
    return min(found)


def show(name, rates):
    c = curve(rates, {2, *BLOOD, *LIVER})
    print(f"{name}: k_tissue_in {rates[0]:.1f}, k_tissue_out {rates[1]:.1f}, k_deep_in {rates[2]:.1f}")
    print("   blood  " + "  ".join(f"{t} min {c[t]['blood']:.3f} ({v})" for t, v in {2: TWO_MINUTES['blood'], **BLOOD}.items()))
    print("   liver  " + "  ".join(f"{t} min {c[t]['liver']:.3f} ({v})" for t, v in {2: TWO_MINUTES['liver'], **LIVER}.items()))
    print("   gut    " + "  ".join(f"{t} min {c[t]['gut']:.3f} ({v:.3f})" for t, v in GUT.items()))
    for flag in (False, True):
        print(f"   sum of squares {'with' if flag else 'without'} the 2-minute points: {sum(x * x for x in misfits(np.log(rates), flag)):.5f}")


if __name__ == "__main__":
    with_two = "--with-two-minutes" in sys.argv
    with_other = True if "--with-other-studies" in sys.argv else "tenth" if "--with-tenth-only" in sys.argv else "liver" if "--with-liver-only" in sys.argv else False
    component = records.read(ROOT, "components", COMPONENT)
    now = [composite.parameter_value(ROOT, component, name) for name in ("k_tissue_in", "k_tissue_out", "k_deep_in")]
    show(f"as in {records.ref(component)}", now)
    print(f"fitting {'with' if with_two else 'without'} the 2-minute points" + {True: ", with the two measurements from other studies", "tenth": ", with the time to a tenth", "liver": ", with the second study's liver at 6 hours", False: ""}[with_other])
    cost, best, _ = fit(with_two, with_other)
    show("fitted", best)
