"""Work out the values of the zinc model that are not taken straight from a source, from the ones that are.

Run from the repository root:  uv run python examples/zinc/fits/healthy_state.py

Nothing here is a fit with freedom to spare: each value below is the one root of one condition, found by bisection
between bounds printed with it, so there are no starting points to vary. The conditions are held with equal, full
weight (each is met exactly).

Taken from sources (see the citations of zinc-systemic and copper-intestinal-zinc-absorption):
- dietary zinc 10 mg/day; plasma zinc 3.25 mg; fast and slow exchanging tissue pools 12.7 and 100.5 mg, returning
  to plasma at 22.3 and 1.49 per day; pools a tracer reaches within days are a tenth of body zinc;
- the gut passes on at most 6 mg/day; the mucosa takes up all luminal zinc (93% and "essentially 100%" absorbed at
  very low intakes are lower bounds on uptake, since what is absorbed has first to be taken up);
- 36.1% of zinc is absorbed from meals giving 11 mg/day by men at their usual state;
- whole-body 65Zn is lost with a half-time of 378 days.
Guessed, and labelled so in the component: urinary zinc 0.5 mg/day.
Kept from the gut component as it was: mucosal zinc 0.6944444 mg in health, which copper absorption reads.

Worked out here:
- frac_Zn_absorbed in health (at 10 mg/day) and with it the zinc secreted into the gut, from balance:
  absorbed = secreted + urine, with secreted zinc reabsorbed like dietary zinc;
- K_Zn_export and k_Zn_shed of the gut, so that the healthy state has that fraction and that mucosal zinc;
- k_secretion, k_urine, k_fast_uptake, k_slow_uptake, k_deep_uptake of the body, from steady state;
- k_deep_return, so that the slowest rate at which a label leaves the body gives the 378-day half-time.
"""

import math

import numpy as np

DIET = 10.0            # mg/day
ZN_ENTEROCYTE = 0.6944444  # mg, healthy mucosal zinc as the gut component had it
F_UPTAKE = 1.0         # share of luminal zinc taken into the mucosa: all of it
VMAX_EXPORT = 6.0      # mg/day
FRACTION_AT_11 = 0.361  # absorbed from 11 mg/day meals at the usual state
PLASMA, FAST, SLOW = 3.25, 12.7, 100.5  # mg
K_FAST_RETURN, K_SLOW_RETURN = 22.3, 1.49  # /day
DEEP_SHARE = 0.9       # share of body zinc that a tracer does not reach within days
URINE = 0.5            # mg/day
HALF_TIME = 378.0      # days


def bisect(function, low, high, tolerance=1e-13):
    """The root of a function that changes sign once between low and high."""
    f_low = function(low)
    if f_low * function(high) > 0:
        raise ValueError(f"no sign change between {low} and {high}")
    while high - low > tolerance * max(1.0, abs(high)):
        middle = 0.5 * (low + high)
        if f_low * function(middle) <= 0:
            high = middle
        else:
            low, f_low = middle, function(middle)
    return 0.5 * (low + high)


def gut_for(fraction):
    """Secretion and the two gut constants that give this fraction absorbed at the healthy state."""
    secreted = (fraction * DIET - URINE) / (1 - fraction)
    lumen = DIET + secreted
    absorbed = fraction * lumen
    k_export_half = VMAX_EXPORT * ZN_ENTEROCYTE / absorbed - ZN_ENTEROCYTE
    k_shed = (F_UPTAKE * lumen - absorbed) / ZN_ENTEROCYTE
    return secreted, k_export_half, k_shed


def fraction_absorbed(lumen, k_export_half, k_shed):
    """Fraction of luminal zinc passed on to blood once mucosal zinc has settled."""
    mucosal = bisect(lambda z: VMAX_EXPORT * z / (k_export_half + z) + k_shed * z - F_UPTAKE * lumen, 0.0, 1e4)
    return VMAX_EXPORT * mucosal / (k_export_half + mucosal) / lumen


def off_at_11(fraction):
    secreted, k_export_half, k_shed = gut_for(fraction)
    return fraction_absorbed(11.0 + secreted, k_export_half, k_shed) - FRACTION_AT_11


def terminal_half_time(k_deep_return, rates):
    """Half-time of the slowest phase of a label's loss from the body."""
    k_fast_uptake, k_slow_uptake, k_secretion, k_urine, fraction, deep = rates
    k_deep_uptake = k_deep_return * deep / PLASMA
    out_of_plasma = k_fast_uptake + k_slow_uptake + k_deep_uptake + k_urine + k_secretion * (1 - fraction)
    matrix = np.array([
        [-out_of_plasma, K_FAST_RETURN, K_SLOW_RETURN, k_deep_return],
        [k_fast_uptake, -K_FAST_RETURN, 0.0, 0.0],
        [k_slow_uptake, 0.0, -K_SLOW_RETURN, 0.0],
        [k_deep_uptake, 0.0, 0.0, -k_deep_return],
    ])
    slowest = max(np.linalg.eigvals(matrix).real)
    return math.log(2) / -slowest


def main():
    # 0.2 to 0.385: below the fraction at which the healthy state would need more than the gut can pass on.
    fraction = bisect(off_at_11, 0.2, 0.385)
    secreted, k_export_half, k_shed = gut_for(fraction)
    k_secretion, k_urine = secreted / PLASMA, URINE / PLASMA
    k_fast_uptake, k_slow_uptake = K_FAST_RETURN * FAST / PLASMA, K_SLOW_RETURN * SLOW / PLASMA
    deep = DEEP_SHARE / (1 - DEEP_SHARE) * (PLASMA + FAST + SLOW)
    rates = (k_fast_uptake, k_slow_uptake, k_secretion, k_urine, fraction, deep)
    # 1e-4 to 1 per day: from a store that hardly exchanges to one that mixes within a day.
    k_deep_return = bisect(lambda k: terminal_half_time(k, rates) - HALF_TIME, 1e-4, 1.0)
    print("gut (copper-intestinal-zinc-absorption)")
    print(f"  frac_Zn_absorbed in health  {fraction:.10g}")
    print(f"  J_Zn_secreted in health     {secreted:.10g} mg/day")
    print(f"  J_Zn_absorbed in health     {fraction * (DIET + secreted):.10g} mg/day")
    print(f"  K_Zn_export                 {k_export_half:.10g} mg")
    print(f"  k_Zn_shed                   {k_shed:.10g} /day")
    print("body (zinc-systemic)")
    print(f"  k_secretion                 {k_secretion:.10g} /day")
    print(f"  k_urine                     {k_urine:.10g} /day")
    print(f"  k_fast_uptake               {k_fast_uptake:.10g} /day")
    print(f"  k_slow_uptake               {k_slow_uptake:.10g} /day")
    print(f"  Zn_deep in health           {deep:.10g} mg")
    print(f"  k_deep_return               {k_deep_return:.10g} /day")
    print(f"  k_deep_uptake               {k_deep_return * deep / PLASMA:.10g} /day")
    print(f"  check: half-time            {terminal_half_time(k_deep_return, rates):.6g} days")
    print(f"  check: fraction at 11 mg/d  {fraction_absorbed(11.0 + secreted, k_export_half, k_shed):.6g}")


if __name__ == "__main__":
    main()
