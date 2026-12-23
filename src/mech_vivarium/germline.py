"""Moving tests of inherited defects from per-tissue gene dials onto the body-wide dial.

Before copper-gene-function existed, a test of an inherited defect lowered a gene's activity
in whichever tissue components the person writing it chose. Such a test is re-run with the
gene's germline dial instead, and the old test is retired in favour of the new one.

A test is left alone when the thing it describes acts on one tissue: a tissue-specific
knockout, a cell line, or a statement about one transport step. Those are named by the
bridging assumptions in ``LOCAL``.
"""

import datetime
import re

from mech_vivarium import records
from mech_vivarium.runner import run_test

GENES = "copper-gene-function"
# per-tissue dial -> the germline dial that replaces it
DIALS = {
    ("copper-intestinal-absorption", "ATP7A_activity"): "ATP7A_germline",
    ("copper-brain-copper", "ATP7A_activity"): "ATP7A_germline",
    ("copper-hepatic-systemic", "ATP7B_activity"): "ATP7B_germline",
    ("copper-brain-copper", "CTR1_activity"): "CTR1_germline",
    # Before the gut named CTR1, a CTR1 defect was put onto the uptake fraction. With
    # CTR1_uptake_dependence at 1 the two are the same multiplier.
    ("copper-intestinal-absorption", "f_uptake"): "CTR1_germline",
}
# The uptake fraction is only a stand-in for CTR1 where a bridging assumption says so.
CTR1_AS_UPTAKE = {
    "assume-bridge-worker-severe-ctr1-pore-variant-as-reduced-f-uptake", "assume-bridge-worker-his120gln-as-partial-f-uptake",
    "assume-bridge-worker-ctr1-arg95his-as-reduced-ctr1-everywhere", "assume-bridge-worker-ctr1-germline-defect-as-gut-and-barrier-ctr1",
    "assume-bridge-worker-ctr1-heterozygote-as-half-ctr1-everywhere", "assume-bridge-worker-slc31a1-dee-as-reduced-ctr1-gut-and-barrier",
}
# Bridging assumptions under which the dial really is one tissue's.
LOCAL = {
    "assume-bridge-worker-atp7a-required-as-near-knockout",                    # a statement about the enterocyte export step
    "assume-bridge-worker-barrier-transport-claim-as-reduced-brain-atp7a",     # a statement about the barrier step
    "assume-bridge-worker-ctr1-knockout-as-reduced-f-uptake",                  # an intestine-specific knockout mouse
    "assume-bridge-worker-ctr1-ko-neuroblastoma-as-barrier-ctr1-dbh-activity",  # a cell line
}


def germline_perturbation(test: dict) -> tuple[list[dict] | None, str]:
    """The test's perturbation with per-tissue gene dials replaced by germline ones.

    Returns ``(None, why)`` when the test should be left as it is.
    """
    perturbation = (test["context"]["conditions"] or {}).get("perturbation") or []
    assumptions = set(test["assumptions"])
    if assumptions & LOCAL:
        return None, f"describes one tissue ({sorted(assumptions & LOCAL)[0]})"
    kept, genes = [], {}
    for multiplier in perturbation:
        key = (multiplier["component"], multiplier["parameter"])
        if key not in DIALS or "factor" not in multiplier or (multiplier["parameter"] == "f_uptake" and not assumptions & CTR1_AS_UPTAKE):
            kept.append(multiplier)
            continue
        genes.setdefault(DIALS[key], set()).add(float(multiplier["factor"]))
    if not genes:
        return None, "no per-tissue gene dial"
    uneven = {gene: sorted(factors) for gene, factors in genes.items() if len(factors) > 1}
    if uneven:
        return None, f"the tissues were given different factors {uneven}"
    return [*kept, *[{"component": GENES, "parameter": gene, "factor": factors.pop()} for gene, factors in sorted(genes.items())]], ""


def remap(root, model: list[str]) -> list[dict]:
    """Re-run every live test of the model that set an inherited defect tissue by tissue.

    ``model`` is the component ids of the model as it stands.
    """
    today = datetime.date.today().isoformat()
    done = []
    for test in records.latest(root, "tests"):
        spec = test["run"]["inputs"]["spec"]
        if not set(spec["model"]) <= set(model):
            continue
        perturbation, why = germline_perturbation(test)
        if perturbation is None:
            if why != "no per-tissue gene dial":
                done.append({"left": records.ref(test), "why": why})
            continue
        before = ", ".join(f"{m['parameter']} in {m['component']} x{m['factor']}" for m in spec["conditions"]["perturbation"])
        after = ", ".join(f"{m['parameter']} in {m['component']} x{m['factor']}" for m in perturbation)
        new = run_test(root, {
            **spec, "model": sorted({*spec["model"], GENES}),
            "conditions": {**spec["conditions"], "perturbation": perturbation},
            "mapping": f"{spec['mapping'].rstrip()}\n\nRe-mapped on {today}. The defect is inherited, so it is now set once, "
                       f"body-wide, where before it was set tissue by tissue. Was: {before}. Now: {after}. Every tissue "
                       f"that reads the gene is affected, including tissues this test did not name when it was written.",
        })
        if new["id"] != test["id"]:
            records.append(root, "tests", {**records.read(root, "tests", test["id"]), "replaced_by": [records.ref(new)]})
        done.append({"from": records.ref(test), "to": records.ref(new), "outcome_before": test["outcome"],
                     "outcome_after": new["outcome"],
                     "ratio_before": (test["prediction"] or {}).get("ratio"), "ratio_after": (new["prediction"] or {}).get("ratio")})
    return done


# How a tissue model written before a gene dial is made to read it: what each rate expression
# gains, and what is declared. One step per dial a tissue came to read, in the order they were
# added, so a model that already has an earlier step gets only the later ones.
READS = {
    "copper-hepatic-systemic": [
        {"inputs": {"ATP7B_function": "body-wide ATP7B function; 1 is normal"},
         "replace": {"ATP7B_activity": "ATP7B_activity * ATP7B_function"}, "parameters": {}},
        {"inputs": {"CTR1_function": "body-wide CTR1 function; 1 is normal"},
         "replace": {"k_hepatic_uptake": "k_hepatic_uptake * (1 - CTR1_hepatic_uptake_dependence * (1 - CTR1_function))"},
         "parameters": {"CTR1_hepatic_uptake_dependence": 0.5}},
        {"from": "copper-chelation", "inputs": {"urinary_clearance_factor": "urinary clearance of plasma copper relative to untreated; 1 with no chelator"},
         "replace": {"k_urine": "k_urine * urinary_clearance_factor"}, "parameters": {}},
        {"from": "copper-oestrogen-status", "inputs": {"Cp_synthesis_factor": "ceruloplasmin synthesis relative to an adult man; 1 in men"},
         "replace": {"Vmax_Cp_load": "Vmax_Cp_load * Cp_synthesis_factor"}, "parameters": {}},
        # The kidney filters copper that is loosely held in plasma. Albumin holds a limited amount tightly, so the
        # loosely held share, and with it urinary clearance, rises as non-ceruloplasmin copper rises. The factor is
        # 1 at healthy non-ceruloplasmin copper, so k_urine keeps its meaning.
        {"inputs": {},
         "replace": {"k_urine": "k_urine * (Cu_plasma_NCC / (K_albumin_Cu + Cu_plasma_NCC)) * ((K_albumin_Cu + Cu_NCC_healthy) / Cu_NCC_healthy)"},
         # "healthy:<name>" is the model's own value of <name> with nothing perturbed. An alternative written
         # around a different healthy state gets its own, so the factor is 1 for it too.
         "parameters": {"K_albumin_Cu": 1.0, "Cu_NCC_healthy": "healthy:Cu_plasma_NCC"}},
    ],
    "copper-intestinal-absorption": [
        {"inputs": {"ATP7A_function": "body-wide ATP7A function; 1 is normal", "CTR1_function": "body-wide CTR1 function; 1 is normal"},
         "replace": {"ATP7A_activity": "ATP7A_activity * ATP7A_function",
                     "f_uptake": "f_uptake * (1 - CTR1_uptake_dependence * (1 - CTR1_function))"},
         "parameters": {"CTR1_uptake_dependence": 1.0}},
    ],
}


def reading_gene_function(text: str, steps: list[dict]) -> str:
    """Antimony ``text`` of a tissue model, changed by ``steps`` so it reads body-wide gene function."""
    for rule in steps:
        lines = []
        for line in text.splitlines():
            code, mark, comment = line.partition("//")
            declares = re.match(r"\s*(\w+)\s*=[^=]", code)
            if not (declares and declares.group(1) in rule["replace"]):  # leave the parameter's own declaration alone
                for name, expression in rule["replace"].items():
                    code = re.sub(rf"\b{name}\b", expression, code)
            lines.append(code + mark + comment)
            if declares and declares.group(1) == next(iter(rule["replace"])):
                indent = re.match(r"\s*", code).group(0)
                lines += [f"{indent}{name} = {rule.get('defaults', {}).get(name, 1.0)};  // input from {rule.get('from', GENES)}: {meaning}"
                          for name, meaning in rule["inputs"].items()]
                lines += [f"{indent}{name} = {value};  // added with the gene dial" for name, value in rule["parameters"].items()]
        if rule.get("add"):  # whole reactions the step brings, placed before the model's rules
            at = next(i for i, line in enumerate(lines) if ":=" in line)
            indent = re.match(r"\s*", lines[at]).group(0)
            lines[at:at] = [f"{indent}{added}" for added in rule["add"]] + [""]
        text = "\n".join(lines) + "\n"
    return text


def update_alternatives(root, model: list[str]) -> list[dict]:
    """Give every undecided alternative of a tissue component a version that reads the gene dial.

    Without this an alternative written before the dial would, if adopted, drop it without
    saying so. Each new version is checked to sit where the old one sat with nothing perturbed.
    """
    from mech_vivarium import composite
    from mech_vivarium.changes import _write_component, sync_parameter_assumptions

    updated = []
    for alternative in records.latest(root, "components"):
        base_id = alternative.get("alternative_to")
        if base_id not in READS or alternative.get("adopted_as"):
            continue
        has = {port["name"] for port in alternative["inputs"]} | {p["name"] for p in alternative["parameters"]}
        source = composite.model_path(root, alternative).read_text()
        # A step applies only where the alternative still has the parameter the step acts through.
        # One that replaced that part of the model with its own structure is left as it is.
        steps = [step for step in READS[base_id] if not {*step["inputs"], *step["parameters"]} <= has
                 and re.search(rf"^\s*{next(iter(step['replace']))}\s*=[^=]", source, re.MULTILINE)]
        if not steps:
            continue
        rule = {"inputs": {name: meaning for step in steps for name, meaning in step["inputs"].items() if name not in has},
                "parameters": {name for step in steps for name in step["parameters"]}}
        base = records.read(root, "components", base_id)
        swapped = [alternative["id"] if component_id == base_id else component_id for component_id in model]

        def healthy():
            return composite.run(root, [records.read(root, "components", cid) for cid in swapped], duration=3650.0, interval=60.0)["healthy"]

        before = healthy()
        steps = [{**step, "parameters": {name: before[value.removeprefix("healthy:")] if isinstance(value, str) else value
                                         for name, value in step["parameters"].items()}} for step in steps]
        text = reading_gene_function(source, steps)
        new = _write_component(
            root, alternative, text,
            inputs=[*alternative["inputs"], *[{"name": name, "units": "relative", "description": "Read from the model."}
                                               for name in rule["inputs"]]],
            parameters=[*alternative["parameters"], *[p for p in base["parameters"] if p["name"] in rule["parameters"]
                                                      and p["name"] not in {q["name"] for q in alternative["parameters"]}]],
            evidence=[*(alternative.get("evidence") or []),
                      f"Changed on {datetime.date.today().isoformat()} to read {', '.join(rule['inputs'])}, as {records.ref(base)} does."])
        after = healthy()
        # A step that scales a rate by a factor built around the model's healthy value leaves an alternative whose
        # own healthy state is slightly different very slightly moved; anything more is a real change.
        moved = {name: (before[name], after[name]) for name in before if abs(after[name] - before[name]) > 0.02 * max(abs(before[name]), 1e-9)}
        if moved:
            raise ValueError(f"{records.ref(new)} does not sit where {records.ref(alternative)} sat with nothing perturbed: {moved}")
        sync_parameter_assumptions(root, new["id"])
        updated.append({"from": records.ref(alternative), "to": records.ref(new)})
    return updated


def note_bridges(root) -> list[str]:
    """Say on each bridging assumption that names a per-tissue gene dial how it is applied now."""
    from mech_vivarium.changes import _revise

    noted = []
    for assumption in records.latest(root, "assumptions"):
        if assumption["kind"] != "bridging" or assumption["id"] in LOCAL or "body-wide" in assumption["standing"]:
            continue
        names = [parameter for (_, parameter) in DIALS if parameter != "f_uptake" and parameter in assumption["claim"]]
        if assumption["id"] in CTR1_AS_UPTAKE:
            names.append("f_uptake")
        if not names:
            continue
        dials = sorted({DIALS[key] for key in DIALS if key[1] in names})
        _revise(root, assumption, standing=f"{assumption['standing'].rstrip()}\nSince {GENES} was added, an inherited defect is "
                                           f"applied body-wide through {', '.join(dials)} in {GENES}, not through the tissue "
                                           f"parameters this text names. The factor is unchanged.")
        noted.append(assumption["id"])
    return noted
