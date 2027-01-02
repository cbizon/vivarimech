"""Set the share of biliary copper excretion left without COMMD1 from the one measurement there is of it.

Run from the repository root:  uv run python examples/copper/fits/bile_without_commd1.py [--liver 11.9] [--bile 0.044]

What is fitted: bile_without_COMMD1 of copper-hepatic-systemic, the factor on biliary excretion with no COMMD1,
relative to what the same hepatocyte copper and the same ATP7B would excrete with COMMD1. Nothing else is changed.

What it is fitted to: one comparison (abstract of PMID:12450209). Eighty minutes after a copper load, bile from a
Bedlington terrier held 26.1 microgram copper per gram dry weight against 598 in a control dog, a ratio of 0.044,
and the terrier's liver held 2,675 microgram per gram dry weight against 224, 11.9 times. So the measurement is of
bile copper in a liver holding 11.9 times the normal copper, and not of bile at equal liver copper. The model's bile
rises steeply with hepatocyte copper, so the share at equal copper is much smaller than 0.044.

How: the model is run with COMMD1_germline at 0 from the healthy state. Liver copper rises. At the time it passes
11.9 times the healthy arm's, biliary excretion (J_biliary) is read as a ratio to the healthy arm's. The share is the
value at which that ratio is 0.044. One number fitted to one number: it is solved by bisection on the logarithm of
the share, from two brackets, and both have to end at the same value.

What is assumed, and is not in the source:
- a ratio of copper concentrations in bile is a ratio of copper excreted in bile (the same bile flow and dry matter);
- bile copper 80 minutes after a load stands for excretion in the dog's steady state: the load itself is not run;
- the dog is the model's person, and how long it took to reach 11.9 times does not matter to what bile is there.

What the run shows, so that a reader need not rerun it to know: see the lines it prints. The share comes out at
0.0033 from both brackets, against the 0.044 first adopted, which was the measured ratio applied at equal liver copper. With a share that
small the liver without COMMD1 is at 17.7 times normal at ten years, where no bile at all gives 18.6, and bile is
0.044 of healthy when liver copper passes 11.9 times (day 499) and 0.040 at ten years.
"""
import argparse
import math
from pathlib import Path

from mech_vivarium import composite, records

ROOT = Path("library")
LIVER, GENES = "copper-hepatic-systemic", "copper-gene-function"
DAYS, STEP, EVERY = 3650.0, 10.0, 30.0


def components():
    model = records.read(ROOT, "models", "copper")
    return composite.with_providers(ROOT, [records.read(ROOT, "components", c) for c in model["components"]])


def course(parts, share):
    """Liver copper and biliary excretion, each over the healthy arm, every 30 days with COMMD1 at 0."""
    times = [EVERY * n for n in range(1, int(DAYS / EVERY) + 1)]
    settings = [{"component": GENES, "parameter": "COMMD1_germline", "value": 0.0},
                {"component": LIVER, "parameter": "bile_without_COMMD1", "value": share}]
    read = composite.run(ROOT, parts, perturbation=settings, periods=[{"days": times[-1], "interval_days": STEP}], read_at=times)
    return [(time, at["perturbed"]["Cu_hepatocyte"] / at["healthy"]["Cu_hepatocyte"],
             at["perturbed"]["J_biliary"] / at["healthy"]["J_biliary"]) for time, at in zip(times, read)]


def bile_at_liver(parts, share, liver):
    """Bile over healthy when liver copper passes ``liver`` times healthy, and when; None if it never does."""
    points = course(parts, share)
    for (t0, l0, b0), (t1, l1, b1) in zip(points, points[1:]):
        if l0 < liver <= l1:
            weight = (liver - l0) / (l1 - l0)
            return b0 + weight * (b1 - b0), t0 + weight * (t1 - t0), points[-1]
    return None, None, points[-1]


def solve(parts, low, high, liver, bile):
    for _ in range(30):
        middle = math.sqrt(low * high)
        got, _, _ = bile_at_liver(parts, middle, liver)
        # Too large a share: the liver never reaches the terrier's copper, or excretes more than the terrier did.
        if got is None or got > bile:
            high = middle
        else:
            low = middle
        if high / low < 1.002:
            break
    return math.sqrt(low * high)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--liver", type=float, default=2675 / 224, help="the terrier's liver copper over the control's")
    parser.add_argument("--bile", type=float, default=26.1 / 598, help="the terrier's bile copper over the control's")
    args = parser.parse_args()
    parts = components()
    print(f"target: bile {args.bile:.4f} of healthy when liver copper is {args.liver:.2f} times healthy")
    for low, high in ((1e-5, 0.05), (1e-4, 0.01)):
        share = solve(parts, low, high, args.liver, args.bile)
        got, when, (_, liver_end, bile_end) = bile_at_liver(parts, share, args.liver)
        print(f"bracket {low:g} to {high:g}: share {share:.5f}; bile {got:.4f} of healthy at day {when:.0f}; "
              f"at ten years liver {liver_end:.2f} times healthy and bile {bile_end:.4f} of healthy")
    for share in (0.0, 0.044):
        got, when, (_, liver_end, bile_end) = bile_at_liver(parts, share, args.liver)
        reached = "never reached" if got is None else f"bile {got:.4f} of healthy at day {when:.0f}"
        print(f"for comparison, share {share:g}: {reached}; at ten years liver {liver_end:.2f} times healthy and bile {bile_end:.4f}")


if __name__ == "__main__":
    main()
