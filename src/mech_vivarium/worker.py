"""The worker: take the top item from the queue, do it, record the trail.

There are five kinds of work, one per kind of queue item:

- **passage**: draw the atomic claims out of a quoted passage, each tied to the words
  it rests on.
- **widen**: look at every claim that could not be tested and add the one component
  that would make the most of them testable.
- **claim**: read an untested claim and write the context for a test of it, or say
  why it cannot test the model. Then run the test.
- **conflict**: propose ways to resolve a disagreement (changes to the model, or an
  assumption that explains it), regress each proposed change, then accept one or
  leave the candidates open.
- **alternative**: run every stored test of a component against its alternative, so
  the two can be told apart. No judgement is needed, so no LLM is called.
- **assumption**: say what data would test an under-examined assumption, search
  PubMed for it, and keep the passages found. Finding nothing is recorded too.

The LLM supplies judgement as structured decisions. Everything that touches the
library goes through the ``apply_*`` functions here, which take a decision as plain
data and can be called without an LLM. Simulation, comparison, regression and
record-keeping are the same deterministic code a person would use from the CLI.

Changes are applied without sign-off. What makes that safe is that nothing is
overwritten: every change is a new version with its regression report, and every
step leaves a ``work`` record.
"""

import threading
import datetime
import hashlib
import json
import re
import subprocess
import tempfile
import urllib.error
from pathlib import Path

from mech_vivarium import compare, composite, definitions, literature, llm, passages, pubmed, records
from mech_vivarium.changes import accept, sync_parameter_assumptions
from mech_vivarium.queue import queue
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import resolve
from mech_vivarium.roadrunner_process import model_ids
from mech_vivarium.runner import run_metadata, run_test

TOLERANCE = 0.1
HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}

SYSTEM = """You work on a library of mechanistic models of normal biology that is tested against claims
from the literature. Disease is a perturbation of the normal model. Every record you help write is
read later by scientists, so write plain, specific prose and never overstate.

Rules:
- Use only component ids, parameter names, observable names and assumption ids that appear in the
  material you are given.
- Do not invent sources, numbers or identifiers. If the material does not support something, say so.
- A model that could not have disagreed with a claim has learned little from agreeing; say so when
  that is the case.
- A parameter change that hides a structural problem is worse than an open conflict."""

def model_for(root, component_ids) -> dict | None:
    """The models record that holds any of these components, if there is one."""
    wanted = set(component_ids)
    return next((m for m in records.latest(root, "models") if wanted & set(m["components"])), None)


def species_for(root, component_ids) -> dict:
    """The species a model describes; human unless its record says otherwise."""
    return (model_for(root, component_ids) or {}).get("species") or HUMAN


STRING, NUMBER = {"type": "string"}, {"type": "number"}
NULLABLE_STRING, NULLABLE_NUMBER = {"type": ["string", "null"]}, {"type": ["number", "null"]}


def _object(required: list[str], **properties) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


# One setting of one parameter in an arm: multiply it by ``factor``, or set it to ``value``. One of the two is null.
SETTING = _object(["component", "parameter", "factor", "value", "after_history"], component=STRING, parameter=STRING,
                  factor=NULLABLE_NUMBER, value=NULLABLE_NUMBER, after_history={"type": ["boolean", "null"]})


def _settings(entries: list[dict]) -> list[dict]:
    """Settings as stored: each with a factor or a value, not both."""
    cleaned = []
    for entry in entries or []:
        if (entry.get("factor") is None) == (entry.get("value") is None):
            raise ValueError(f"a setting needs exactly one of factor and value: {entry}")
        kind = "value" if entry.get("value") is not None else "factor"
        cleaned.append({"component": entry["component"], "parameter": entry["parameter"], kind: float(entry[kind]),
                        **({"after_history": True} if entry.get("after_history") else {})})
    return cleaned


CLAIM_SCHEMA = _object(
    ["decision", "reason", "mapping", "reference", "perturbation", "history_days", "duration_days", "reference_duration_days", "comparison",
     "could_have_disagreed", "assumptions", "new_assumptions"],
    decision={"enum": ["test", "uninformative"]},
    reason=STRING,
    mapping=STRING,
    reference={"type": "array", "items": SETTING},
    perturbation={"type": "array", "items": SETTING},
    history_days=NULLABLE_NUMBER,
    duration_days=NULLABLE_NUMBER,
    reference_duration_days=NULLABLE_NUMBER,
    comparison={"anyOf": [{"type": "null"}, _object(
        ["kind", "observable", "expected", "low", "high", "arm", "reading"],
        kind={"enum": ["direction", "ratio_range", "value_range"]}, observable=STRING,
        expected={"enum": ["increased", "decreased", "unchanged", None]}, low=NULLABLE_NUMBER, high=NULLABLE_NUMBER,
        arm={"enum": ["healthy", "perturbed", None]}, reading=STRING)]},
    could_have_disagreed=STRING,
    assumptions={"type": "array", "items": STRING},
    new_assumptions={"type": "array", "items": _object(["slug", "claim", "alternative", "standing", "condition"],
                                                       slug=STRING, claim=STRING, alternative=STRING,
                                                       standing=STRING, condition=STRING)},
)

CHANGE_SCHEMA = _object(["component", "parameter", "value", "replace", "with"], component=NULLABLE_STRING,
                        parameter=NULLABLE_STRING, value=NULLABLE_NUMBER, replace=NULLABLE_STRING,
                        **{"with": NULLABLE_STRING})
PROPOSE_SCHEMA = _object(
    ["candidates", "data_needed"],
    candidates={"type": "array", "items": _object(["kind", "reason", "changes", "assumptions"],
                                                  kind={"enum": ["change", "explanation", "cause"]}, reason=STRING,
                                                  changes={"type": "array", "items": CHANGE_SCHEMA},
                                                  assumptions={"type": "array", "items": STRING})},
    data_needed=STRING,
)
DECIDE_SCHEMA = _object(["choice", "reason"], choice={"type": "integer"}, reason=STRING)

REQUEST_SCHEMA = _object(["need", "pubmed_queries"], need=STRING,
                         pubmed_queries={"type": "array", "items": STRING, "maxItems": 2})
EXTRACT_SCHEMA = _object(
    ["claims", "note"],
    claims={"type": "array", "items": _object(
        ["pmid", "quote", "evidence_source", "organism", "relevance"], pmid=STRING, quote=STRING,
        evidence_source={"enum": ["HUMAN_CLINICAL", "MODEL_ORGANISM", "IN_VITRO", "COMPUTATIONAL", "OTHER"]},
        organism=STRING, relevance=STRING)},
    note=STRING,
)


SPLIT_SCHEMA = _object(
    ["claims", "note"],
    claims={"type": "array", "items": _object(
        ["statement", "span", "attachments", "tests"], statement=STRING, span=STRING,
        attachments={"type": "array", "items": {"type": "integer"}}, tests={"type": "array", "items": STRING})},
    note=STRING,
)


REVIEW_SCHEMA = _object(
    ["verdict", "parts", "note"],
    verdict={"enum": ["single", "bundled"]},
    parts={"type": "array", "items": _object(
        ["claim", "kind", "expected", "low", "high", "arm", "reading", "could_have_disagreed"], claim=STRING,
        kind={"enum": ["direction", "ratio_range", "value_range"]},
        expected={"enum": ["increased", "decreased", "unchanged", None]}, low=NULLABLE_NUMBER, high=NULLABLE_NUMBER,
        arm={"enum": ["healthy", "perturbed", None]}, reading=STRING, could_have_disagreed=STRING)},
    note=STRING,
)


# What a flux is, beyond its rate expression. See ``definitions``.
FLUX = _object(["reaction", "readable_as", "label", "meaning", "from", "to", "units", "measured_as"], **{
    "reaction": STRING, "readable_as": STRING, "label": STRING, "meaning": STRING, "from": STRING, "to": STRING,
    "units": STRING, "measured_as": STRING})
FLUX_NOTES = """Every flux you write has to mean something beyond its equation, or no claim can be matched to it.
For each flux give:
- reaction: its label in the model.
- readable_as: the name of a quantity in the model that equals its rate, written as
  `J_name := rate_expression;`. A test reads the flux through it.
- label: two to four plain words for a diagram.
- meaning: the process it stands for, in one sentence.
- from, to: where the material comes from and where it goes.
- units.
- measured_as: the measurement it corresponds to, or "Not measured directly" and what it shows as."""

STRUCTURE_SCHEMA = _object(
    ["component", "name", "reason", "assumption", "model", "new_parameters", "new_inputs", "fluxes"],
    component=STRING, name=STRING, reason=STRING, new_inputs={"type": "array", "items": STRING},
    fluxes={"type": "array", "items": FLUX},
    assumption=_object(["claim", "alternative", "standing"], claim=STRING, alternative=STRING, standing=STRING),
    model=STRING,
    new_parameters={"type": "array", "items": _object(["name", "units", "basis"], name=STRING, units=STRING, basis=STRING)},
)


EXTEND_SCHEMA = _object(
    ["decision", "reason", "name", "description", "model", "inputs", "outputs", "parameters", "assumptions", "condition", "fluxes"],
    decision={"enum": ["extend", "out_of_scope"]}, reason=STRING, name=STRING, description=STRING, model=STRING,
    fluxes={"type": "array", "items": FLUX},
    inputs={"type": "array", "items": STRING},
    outputs={"type": "array", "items": _object(["name", "units", "description"], name=STRING, units=STRING, description=STRING)},
    parameters={"type": "array", "items": _object(["name", "units", "basis"], name=STRING, units=STRING, basis=STRING)},
    assumptions={"type": "array", "items": _object(["claim", "alternative", "standing"], claim=STRING, alternative=STRING,
                                                   standing=STRING)},
    condition=STRING,
)


DETAILS_SCHEMA = _object(["lines", "note"], lines={"type": "array", "items": STRING}, note=STRING)


PLAN_SCHEMA = _object(
    ["proposals", "note"],
    proposals={"type": "array", "items": _object(["name", "adds", "reads", "claims", "why"], name=STRING, adds=STRING,
                                                 reads={"type": "array", "items": STRING},
                                                 claims={"type": "array", "items": STRING}, why=STRING)},
    note=STRING,
)


# --- what the LLM is shown ---------------------------------------------------

def _component_brief(root, component: dict) -> dict:
    return {
        # A model the library imported has parameter names and nothing else to say what they do,
        # so its equations are shown. A component written here documents itself.
        **({"model_source": composite.model_text(root, component), "source": component["source"]}
           if component.get("source") else {}),
        "id": component["id"], "version": component["version"], "name": component["name"],
        "description": component["description"], "alternative_to": component.get("alternative_to"),
        "differs_by": component.get("differs_by"), "context": component["context"],
        "outputs": component["outputs"],
        "parameters": [{"name": p["name"], "units": p["units"],
                        "value": composite.parameter_value(root, component, p["name"]), "basis": p["basis"]}
                       for p in component["parameters"]],
    }


# The most assumptions and other tests a prompt carries. The library grows without limit and a
# prompt that lists all of it grows with it: late in the first long run a conflict step cost ten
# times what it did at the start.
MAX_ASSUMPTIONS, MAX_OTHER_TESTS = 60, 40


def _assumption_briefs(root, kinds=("structural", "bridging", "data"), components=(), named=()) -> list[dict]:
    """Assumptions worth showing: those named, then those that apply to the given components, then
    the mapping assumptions most tests have used. Capped."""
    assumptions = [a for a in records.latest(root, "assumptions") if a["kind"] in kinds]
    used = {}
    for test in records.latest(root, "tests"):
        for assumption_id in test["assumptions"]:
            used[assumption_id] = used.get(assumption_id, 0) + 1
    wanted, components = set(named), set(components)

    def rank(a):
        return (a["id"] not in wanted, not (components & set(a["applies_to"])), -used.get(a["id"], 0), a["id"])

    return [{"id": a["id"], "kind": a["kind"], "claim": a["claim"], "applies_to": a["applies_to"],
             "standing": a["standing"][:400]} for a in sorted(assumptions, key=rank)[:MAX_ASSUMPTIONS]]


def _dump(**material) -> str:
    return "\n\n".join(f"## {name}\n{json.dumps(value, indent=1, default=str)}" for name, value in material.items())


# --- claim -------------------------------------------------------------------

CLAIM_TASK = """Decide whether this claim can test the model, and if so write the context for the test.
The claim is one proposition drawn from a passage. Test that proposition only; other things the
passage says are other claims with their own tests.

A test runs the model twice and compares one observable between the two runs. Each run is the
model with a list of settings. A setting multiplies a parameter (factor) or sets it (value, for a
switch such as female or pregnant, which is 0 or 1). Time is in days.
- "perturbation" is the settings of the arm the claim is about.
- "reference" is the settings of the arm it is compared with. Leave it empty to compare with the
  model as written, which is a healthy adult man. Give it whenever the comparison in the claim is
  not with a healthy man: a woman against a woman, a treated patient against an untreated one (the
  disease in both, the treatment in one), a patient against a carrier. A setting shared by both
  arms is listed in both.
- "reference_duration_days" reads the reference arm at an earlier or later time than the other
  arm, for a claim about the same person at two times; then both arms have the same settings.
  Leave it null otherwise.
- "history_days" gives both arms a past before the period the claim is about. Every setting holds
  through it except those marked "after_history": true, which are applied when it ends;
  "duration_days" then counts from there. Use it when something is done to people who already
  have their condition: a labelled dose given to a patient, a treatment started after years of
  disease, a diet changed in someone settled on another. The disease is a plain setting, the dose
  or treatment is marked after_history, and duration_days is the time from the dose or the start
  of treatment to the measurement. Leave history_days null, and after_history null, otherwise.
In records the reference arm is called "healthy" and the other "perturbed", whatever they hold.
- decision "uninformative": the model has no observable the claim bears on, or the claim is not about
  something the model represents. Give the reason; leave perturbation empty and comparison null.
- decision "test": give the perturbation that maps the claim's setting onto the model (a disease as
  reduced transporter activity, and so on), the duration, and the comparison.
  - An inherited defect of a gene belongs to the whole body. If the model has a component that
    writes a body-wide function for that gene, perturb that component's parameter for the gene, once.
    Use a tissue component's own activity parameter only for something that acts on that tissue
    alone: a tissue-specific knockout, a cell line, a drug acting there, a claim about one step.
  - kind "direction": expected is increased, decreased or unchanged, perturbed arm against healthy arm.
  - kind "ratio_range": low and high bound the perturbed/healthy ratio; leave one null for a
    one-sided bound. Use only if the claim gives numbers.
  - kind "value_range": low and high bound the value of one arm, in the observable's units. Use only if
    the claim gives numbers you can convert to those units, and show the conversion in "reading".
- mapping: how the source's setting (species, patients, system, time) was mapped onto the simulation,
  and what was lost. Where the paper's own conditions are given, use them: set the model's intake,
  dose or duration to the study's, and convert its units to the model's, showing the arithmetic.
- reading: which words of the claim were read as this comparison.
- could_have_disagreed: whether this model could have failed this test, and why.
- assumptions: ids of existing assumptions the test invokes. Reuse an existing mapping assumption
  where one fits. Put a new one in new_assumptions only when the mapping needs an assumption that is
  not in the list."""


DETAILS_TASK = """A claim from this paper is about to be tested against a model. Copy out the lines of the
paper that state the conditions under which the claimed quantity was measured: who or what was
studied and how many, doses or intakes with units, how long, the method and what exactly it
measures, and the units of the result. Each entry is ONE whole line or one sentence, copied
exactly; it is checked against the text and dropped if it does not match. At most ten. If the
paper does not state the conditions, return an empty list and say so in note."""


def source_details(claim: dict, ask=llm.ask, root=None) -> tuple[list[str], list[dict]]:
    """Lines from the claim's paper stating the conditions of what it measured, where the full text
    is open access or has been added to the reading cache of the library at ``root``. Returns the
    lines (verbatim-checked) and usage."""
    reference = claim["source"].get("reference", "")
    if not reference.startswith("PMID:"):
        return [], []
    text = literature.kept_fulltext(root, reference) if root is not None else None
    if not text:
        pmcid = pubmed.pmc_id(reference.removeprefix("PMID:"))
        text = pubmed.fulltext(pmcid) if pmcid else None
    if not text:
        return [], []
    answer, used = ask(SYSTEM, DETAILS_TASK + "\n\n" + _dump(claim={"statement": claim["statement"], "span": claim.get("span")})
                       + "\n\n## full text\n" + text, DETAILS_SCHEMA, model="sonnet", effort="low")
    squashed = passages.squash(text)
    return [line for line in map(passages.squash, answer["lines"]) if line in squashed], [used]


def decide_claim(root, claim: dict, model: list[str], ask=llm.ask, details=()) -> tuple[dict, dict]:
    components = [records.read(root, "components", component_id) for component_id in model]
    passage = records.read_ref(root, "passages", claim["passage"])["text"] if claim.get("passage") else None
    prompt = CLAIM_TASK + "\n\n" + _dump(
        claim=claim, passage_the_claim_was_drawn_from=passage,
        conditions_stated_in_the_paper=list(details) or "The paper's full text was not read.", model_components=[_component_brief(root, c) for c in components],
        existing_assumptions=_assumption_briefs(root, components=model, named=claim["assumptions"]),
        earlier_tests_of_the_same_source=[
            {"claim": t["compares"]["claim"], "conditions": t["context"]["conditions"], "mapping": t["context"]["mapping"]}
            for t in records.latest(root, "tests") if t["context"]["conditions"]][:6])
    return ask(SYSTEM, prompt, CLAIM_SCHEMA)


def coupling_interval(duration: float) -> float:
    """How often components exchange values during a run.

    A component sees what another wrote at the start of each interval, so an effect takes
    one interval to cross from one component to the next. The interval is therefore kept to
    a fortieth of the run at most, and never more than 30 days.
    """
    return min(30.0, duration / 40.0)


def _check_comparison(comparison: dict):
    """A decision must give what its kind of comparison needs. A range may be one-sided."""
    kind = comparison["kind"]
    if kind == "direction" and comparison.get("expected") is None:
        raise ValueError("a direction comparison needs expected")
    if kind != "direction" and comparison.get("low") is None and comparison.get("high") is None:
        raise ValueError(f"a {kind} comparison needs a low bound, a high bound or both")
    if kind == "value_range" and comparison.get("arm") is None:
        raise ValueError("a value_range comparison needs arm")


def apply_claim_decision(root, claim: dict, decision: dict, model: list[str], details=()) -> list[dict]:
    """Write any new assumptions the decision needs, then run and record the test."""
    actions = []
    assumptions = list(decision["assumptions"])
    for new in decision["new_assumptions"]:
        slug = re.sub(r"[^a-z0-9]+", "-", new["slug"].lower()).strip("-").removeprefix("assume-bridge-")
        assumption_id = f"assume-bridge-worker-{slug}"
        if not records.versions(root, "assumptions", assumption_id):
            records.append(root, "assumptions", {
                "id": assumption_id, "claim": new["claim"], "kind": "bridging",
                "context": {"disease": claim["context"].get("disease"), "species": species_for(root, model),
                            "condition": new["condition"]},
                "applies_to": [], "evidence": {"for": [], "against": []}, "alternative": new["alternative"],
                "standing": f"Written by the worker to run a test of {records.ref(claim)}. {new['standing']}",
                "created": datetime.date.today().isoformat(),
            })
            actions.append({"wrote": "assumption", "ref": f"{assumption_id}@v1"})
        assumptions.append(assumption_id)

    spec = {"claim": claim["id"], "model": model, "mapping": decision["mapping"],
            **({"source_details": list(details)} if details else {})}
    if decision["decision"] == "uninformative":
        spec["uninformative_because"] = decision["reason"]
    else:
        comparison = decision["comparison"]
        if comparison is None or decision["duration_days"] is None:
            raise ValueError("a test decision needs a comparison and a duration")
        duration = float(decision["duration_days"])
        fields = {"direction": ("expected",), "ratio_range": ("low", "high"), "value_range": ("arm", "low", "high")}
        reference = _settings(decision.get("reference"))
        spec["conditions"] = {"perturbation": _settings(decision["perturbation"]), "duration_days": duration,
                              "interval_days": coupling_interval(duration),
                              **({"reference": reference} if reference else {}),
                              **({"history_days": float(decision["history_days"])} if decision.get("history_days") is not None else {}),
                              **({"reference_duration_days": float(decision["reference_duration_days"])}
                                 if decision.get("reference_duration_days") is not None else {})}
        spec["comparison"] = {"kind": comparison["kind"], "observable": comparison["observable"],
                              **{field: comparison[field] for field in fields[comparison["kind"]]},
                              **({"tolerance": TOLERANCE} if comparison["kind"] == "direction" else {}),
                              "reading": comparison["reading"]}
        _check_comparison(spec["comparison"])
        spec["could_have_disagreed"] = decision["could_have_disagreed"]
        spec["assumptions"] = sorted(set(assumptions))
    test = run_test(root, spec)
    actions.append({"wrote": "test", "ref": records.ref(test), "outcome": test["outcome"]})
    return actions


# --- passage -----------------------------------------------------------------

SPLIT_TASK = """Draw the atomic claims out of this passage.

A passage is a quoted sentence or two from a source. It often says several things at once. Each
separate thing it asserts is one claim, and each claim will be tested on its own.
- statement: the proposition in plain words, complete enough to stand without the passage. Name
  the disease, organism or setting the passage is about, taking it from the context given. Do not
  add anything the passage does not say.
- span: the exact words of the passage the claim rests on, copied character for character. It is
  checked against the passage and the claim is dropped if it does not match.
- attachments: the passage lists the places it was cited from, numbered from 0. Give the numbers
  of the ones that cited it for this claim; leave the list empty if none did.
- tests: only if earlier tests are listed: the ids of those that tested this claim. Each id goes
  under at most one claim. Otherwise leave it empty.
One claim per distinct assertion: "low A, increased B and increased C" is three claims. Do not
split a single assertion into fragments, and do not make a claim of background that asserts
nothing testable about biology (who was studied, what a method is). If the passage asserts
nothing, return no claims and say why in note."""


def decide_split(root, passage: dict, earlier_tests=(), ask=llm.ask) -> tuple[dict, dict]:
    shown = {"text": passage["text"], "source": passage["source"], "context": passage["context"],
             "cited_from": [{"number": index, **{key: a.get(key) for key in ("about", "supports", "explanation",
                                                                              "relevance", "organism")
                                                 if a.get(key) is not None}}
                            for index, a in enumerate(passage["attachments"])]}
    return ask(SYSTEM, SPLIT_TASK + "\n\n" + _dump(passage=shown, earlier_tests=list(earlier_tests)), SPLIT_SCHEMA,
               model="sonnet", effort="medium")


# --- structure ---------------------------------------------------------------

ANTIMONY_NOTES = """Antimony, as used here:
- `model name()` ... `end`. Amounts are mg and time is days.
- `compartment c = 1;` then `species X in c; X = 10;` for a pool and its starting amount.
- `k = 0.5;` for a parameter. Put the meaning and units in a `//` comment on the line.
- `label: A -> B; rate_expression;` for a flux. `-> A` is an inflow and `A ->` is a loss.
- `Y := expression;` for a quantity computed from others (a flux, a total).
- Use `^` for powers. No events, no piecewise, no functions other than arithmetic."""

STRUCTURE_TASK = """An assumption has been named as the cause of misfits the model cannot fix by changing a
number. Write an alternative to one of the model's components that replaces the assumption.

- component: the id of the model component your alternative replaces. Usually the one the
  assumption applies to; but if the fault is that another component ignores something this one
  writes, replace that other component.
- model: the complete Antimony text of the alternative. Change as little as you can: keep every
  pool, flux and parameter the misfits do not concern, with the same names and values.
- It must still define every output of the component it replaces, and read every input, by the
  same names, so it can be swapped in.
- new_inputs: it may also read quantities that OTHER components of the model write. List their
  names, and declare each as a parameter in the Antimony with its healthy value as the default.
  Otherwise leave the list empty.
- Calibrate it. With nothing perturbed it must sit at the same steady state as the base component:
  choose the new parameters so that every flux and pool is unchanged at the healthy values, and
  start the pools at those values. Show the arithmetic in "reason".
- new_parameters: every parameter you add, with units and an honest basis. If a value is a guess,
  say so. If a value comes from what a claim reports, say which.
- assumption: the assumption the alternative makes in place of the old one. claim states it;
  alternative states what would be true if it were wrong; standing says how well it is supported,
  which is usually: unexamined, written to fit these misfits.
- name: two or three words for the alternative, such as "saturable uptake".
- reason: why this structure, what it predicts for the misfits, and what it might break.
- fluxes: one entry for every flux your alternative adds to the component. Leave it empty if it
  adds none; fluxes the component already had keep their definitions.
Do not add anything the misfits do not call for.

""" + FLUX_NOTES + "\n\n" + ANTIMONY_NOTES


def blamed_tests(root, assumption_id: str) -> list[dict]:
    """The live tests whose accepted resolution names this assumption as the cause."""
    live = {test["id"]: test for test in records.latest(root, "tests")}
    found = {}
    for resolution in records.latest(root, "resolutions"):
        if resolution["decision"] == "cause_identified" and resolution["status"] == "accepted" \
                and assumption_id in resolution["assumptions"]:
            for reference in resolution["tests"]:
                test = live.get(reference.rpartition("@v")[0])
                if test and test["outcome"] == "disagrees_unresolved":
                    found[test["id"]] = test
    return list(found.values())


def _test_brief(test: dict) -> dict:
    return {"test": records.ref(test), "claim": test["observed"]["statement"], "conditions": test["context"]["conditions"],
            "expected": test["observed"]["expected"], "method": {k: v for k, v in test["method"].items() if k != "description"},
            "model_gave": test["prediction"], "outcome": test["outcome"]}


def decide_structure(root, assumption: dict, model: list[str], ask=llm.ask) -> tuple[dict, dict]:
    components = model_components(root, model)
    others = [t for t in records.latest(root, "tests") if t["prediction"] and t["outcome"] == "agrees"
              and {reference.rpartition("@v")[0] for reference in t["compares"]["model"]} <= set(model)]
    healthy = composite.run(root, components, duration=3650.0, interval=30.0)["healthy"]
    prompt = STRUCTURE_TASK + "\n\n" + _dump(
        assumption_named_as_the_cause=assumption,
        model_components=[{**_component_brief(root, c), "model_source": composite.model_text(root, c)} for c in components],
        healthy_values_of_what_the_model_writes=healthy,
        misfits=[_test_brief(t) for t in blamed_tests(root, assumption["id"])],
        tests_that_agree_now_and_should_not_break=[_test_brief(t) for t in others][:25])
    return ask(SYSTEM, prompt, STRUCTURE_SCHEMA, effort="high")


# A difference smaller than this, in the quantity's own units, is no difference when an alternative is checked against its base.
# Scar in a healthy liver sits near one part in a million, left by the start-up transient of a coarsely coupled run;
# no quantity of the models is meaningfully that small.
NEGLIGIBLE = 1e-5


def build_alternative(root, model: list[str], base: dict, assumption: dict, proposal: dict,
                      author: str = "worker") -> tuple[dict, list[dict]]:
    """Check a proposed alternative component and write it, with its assumption.

    It must load, offer the base component's inputs and outputs, and with nothing
    perturbed sit at the base model's steady state. Raises ``ValueError`` if not.
    ``author`` is who wrote the proposal: "worker" or "hand".
    """
    by = {"worker": "by the worker", "hand": "by hand"}[author]
    slug = re.sub(r"[^a-z0-9]+", "-", proposal["name"].lower()).strip("-")
    alt_id = f"{base['id']}-{slug}"
    if records.versions(root, "components", alt_id):
        raise ValueError(f"a component {alt_id} already exists")
    text = proposal["model"].strip() + "\n"
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / "probe.ant"
        probe.write_text(text)
        try:
            ids = model_ids(str(probe))
        except Exception as problem:  # Antimony and RoadRunner raise their own error types
            raise ValueError(f"the proposed model does not load: {problem}") from None
    missing = [port["name"] for port in base["outputs"] if port["name"] not in ids["readable"]]
    missing += [port["name"] for port in base["inputs"] if port["name"] not in ids["parameters"]]
    if missing:
        raise ValueError(f"the proposed model lacks inputs or outputs of {base['id']}: {missing}")
    # A new input may come from the model's other components, or from a component of another model
    # in the library: a run pulls in whatever writes what its components read.
    written_elsewhere = {port["name"]: port for c in records.latest(root, "components")
                         if c["id"] != base["id"] and not c.get("alternative_to") and c.get("adopted_as") != "rejected"
                         for port in c["outputs"]}
    new_inputs = [name for name in proposal.get("new_inputs") or [] if name not in {port["name"] for port in base["inputs"]}]
    bad_inputs = [name for name in new_inputs if name not in written_elsewhere or name not in ids["parameters"]]
    if bad_inputs:
        raise ValueError(f"new_inputs must be written by another component in the library and be parameters of the "
                         f"proposed model: {bad_inputs}")
    # An alternative may write more than its base does, never less.
    new_outputs = [port for port in proposal.get("new_outputs") or [] if port["name"] not in {p["name"] for p in base["outputs"]}]
    unreadable = [port["name"] for port in new_outputs if port["name"] not in ids["readable"]]
    taken = [port["name"] for port in new_outputs if port["name"] in written_elsewhere]
    if unreadable or taken:
        raise ValueError(f"new_outputs must be readable in the proposed model and written by nothing else: "
                         f"not readable {unreadable}, already written {taken}")
    # Fluxes the alternative adds to its base have to be defined; the rest keep the base's definitions.
    inherited = {flux["reaction"]: flux for flux in definitions.fluxes_of(root, base["id"])}
    its_fluxes = set(definitions.reactions(text))
    added_fluxes = its_fluxes - set(definitions.reactions(composite.model_text(root, base)))
    given = {flux["reaction"]: flux for flux in proposal.get("fluxes") or []}
    alt_fluxes = [given.get(name) or inherited[name] for name in sorted(its_fluxes) if name in given or name in inherited]
    definitions.check(alt_fluxes, added_fluxes, {*ids["readable"]})
    # A parameter the proposal describes is taken from the proposal, also when the base has one of that name: an
    # alternative that gives a kept parameter a new value has to say what the new value rests on.
    described = {p["name"] for p in proposal["new_parameters"]}
    kept = [p for p in base["parameters"] if p["name"] in ids["parameters"] and p["name"] not in described]
    added = [p for p in proposal["new_parameters"] if p["name"] in ids["parameters"] and p["name"] not in new_inputs]
    unknown = [p["name"] for p in proposal["new_parameters"] if p["name"] not in ids["parameters"]]
    if unknown:
        raise ValueError(f"new_parameters names parameters the model does not have: {unknown}")

    # A setting of the base that the alternative no longer has, with the setting that stands in its place.
    replaced_settings = proposal.get("replaced_settings") or []
    base_parameters = {p["name"] for p in base["parameters"]}
    bad = [entry for entry in replaced_settings
           if entry["parameter"] not in base_parameters or entry["parameter"] in ids["parameters"]
           or entry["by"] not in ids["parameters"] or not float(entry["factor"]) > 0 or not entry.get("why")]
    if bad:
        raise ValueError(f"replaced_settings must name a parameter of {base['id']} that the proposed model lacks, the "
                         f"parameter that replaces it, a positive factor and why: {bad}")

    directory = records.record_path(root, "components", alt_id, 1).parent
    directory.mkdir(parents=True)
    (directory / "v1.ant").write_text(text)
    component = {
        "context": base["context"], "outputs": [*base["outputs"], *new_outputs],
        "inputs": [*base["inputs"], *[{"name": name, "units": written_elsewhere[name]["units"],
                                       "description": "Read from the model."} for name in new_inputs]],
        "id": alt_id, "name": f"{base['name']}, {proposal['name']}",
        "description": f"Alternative to {base['id']} written {by}: {proposal['name']}. {proposal['reason']}"
                       + ("".join(f"\nMeant to differ in health: {name}. {why}" for name, why in (proposal.get("changes_in_health") or {}).items())),
        "alternative_to": base["id"], "differs_by": [assumption["id"]], "written_by": author,
        # Claims it was written with in view: those blamed on the assumption it drops, and any the proposal names.
        "written_for": sorted({*(test["compares"]["claim"] for test in blamed_tests(root, assumption["id"])),
                               *(records.ref(records.read(root, "claims", claim_id)) for claim_id in proposal.get("written_for") or [])}),
        "model": {"file": "v1.ant", "format": "antimony", "sha256": hashlib.sha256(text.encode()).hexdigest()},
        "parameters": [*kept, *[{**p, "basis": f"Written {by}. {p['basis']}"} for p in added]],
        "evidence": [], "created": datetime.date.today().isoformat(),
        **({"replaced_settings": replaced_settings} if replaced_settings else {}),
    }
    written = records.append(root, "components", component)

    # With nothing perturbed it must sit where the base model sits, and move no more than the base does: the base
    # itself carries small transients from the coupling interval, and those are not the alternative's doing.
    def healthy(component_ids, duration):
        components = composite.with_providers(root, [records.read(root, "components", cid) for cid in component_ids])
        return composite.run(root, components, duration=duration, interval=30.0)["healthy"]

    swapped = [alt_id if component_id == base["id"] else component_id for component_id in model]
    try:
        reference, late, early = healthy(model, 3650.0), healthy(swapped, 3650.0), healthy(swapped, 1800.0)
        reference_early = healthy(model, 1800.0)
        # A proposal may say that a healthy value is meant to move, and why: a rate the literature contradicts,
        # changed with the levels held. Those are left out of the comparison and named in the description.
        meant = proposal.get("changes_in_health") or {}
        absent = sorted(set(meant) - set(reference))
        if absent:
            raise ValueError(f"changes_in_health names outputs the base does not write: {absent}")
        off = {name: (late[name], reference[name]) for name in reference if name not in meant
               and abs(late[name] - reference[name]) > max(0.1 * abs(reference[name]), NEGLIGIBLE)}
        base_drift = {name: reference[name] - reference_early[name] for name in reference}
        drifting = {name: (early[name], late[name]) for name in late
                    if abs(late[name] - early[name] - base_drift.get(name, 0.0)) > max(0.02 * abs(late[name]), NEGLIGIBLE)}
        if off or drifting:
            raise ValueError(f"with nothing perturbed the alternative does not sit at the base steady state: "
                             f"off {off}, still moving {drifting}")
    except Exception as problem:
        # The record is append-only, so the failed attempt stays; mark it so it is never offered.
        records.append(root, "components", {**written, "adopted_as": "rejected", "description":
                                            f"{written['description']}\nRejected at validation: {problem}"})
        raise ValueError(str(problem)) from None

    new = proposal["assumption"]
    assumption_id = f"assume-struct-{author}-{slug}-{base['id'].removeprefix('copper-')}"
    records.append(root, "assumptions", {
        "id": assumption_id, "claim": new["claim"], "kind": "structural", "context": base["context"],
        "applies_to": [alt_id], "evidence": {"for": [], "against": []}, "alternative": new["alternative"],
        "alternative_component": base["id"],
        "standing": f"Written {by} as the alternative to {assumption['id']}. {new['standing']}",
        "created": datetime.date.today().isoformat(),
    })
    actions = [{"wrote": "component", "ref": records.ref(written)}, {"wrote": "assumption", "ref": f"{assumption_id}@v1"}]
    if alt_fluxes:
        actions.append({"wrote": "definition", "ref": records.ref(definitions.record(root, alt_id, alt_fluxes))})
    actions += [{"wrote": "assumption", "ref": reference} for reference in sync_parameter_assumptions(root, alt_id)]
    return written, actions


def work_structure(root, assumption: dict, model: list[str], ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Write an alternative for a blamed assumption, test it, and adopt it if the tests support it."""
    usage = []
    if not set(assumption["applies_to"]) & set(model):
        raise ValueError(f"{assumption['id']} applies to no component of the model")
    proposal, used = decide_structure(root, assumption, model, ask=ask)
    usage.append(used)
    base_id = proposal["component"]
    if base_id not in model:
        raise ValueError(f"the proposal replaces {base_id!r}, which is not a component of the model")
    base = records.read(root, "components", base_id)
    alternative, actions = build_alternative(root, model, base, assumption, proposal)
    more, decision, used = try_alternative(root, assumption, alternative, proposal["reason"], ask=ask)
    usage.append(used)
    return actions + more, f"{proposal['reason']}\nDecision: {decision}", usage


def compared(comparison: dict) -> dict:
    return {"wrote": "comparison", "ref": records.ref(comparison), **comparison["summary"]}


def try_alternative(root, assumption: dict, alternative: dict, reason: str, ask=llm.ask) -> tuple[list[dict], str, dict]:
    """Compare a checked alternative with the model on the model's tests, regress the swap, and adopt
    it if the deciding step accepts the regression."""
    actions = [compared(compare.compare(root, alternative))]
    tests = blamed_tests(root, assumption["id"])
    if not tests:
        # The misfits that were blamed on the assumption have since been settled another way.
        return actions, ("No live misfit is blamed on this assumption any more, so there is nothing to adopt it for. "
                         "It stays as an alternative; its comparison with the model is recorded."), \
            {"model": "none", "cost_usd": 0.0}
    candidate = {"kind": "change", "reason": reason, "assumptions": [],
                 "changes": [{"component": None, "parameter": None, "value": None,
                              "replace": alternative["alternative_to"], "with": alternative["id"]}]}
    evaluated = regress_candidates(root, tests[0], [candidate])
    decided, used = decide_resolution(tests[0], evaluated, ask=ask)
    actions += apply_resolution(root, tests[0], evaluated, decided["choice"], decided["reason"])
    return actions, decided["reason"], used


# --- widening the model ------------------------------------------------------

def model_components(root, model: list[str]) -> list[dict]:
    return [records.read(root, "components", component_id) for component_id in model]


def build_component(root, model: list[str], claim, proposal: dict, prefix: str = "copper",
                    author: str = "worker") -> tuple[dict, list[dict]]:
    """Check a proposed new component and write it, with its assumptions.

    It must load, read only what the model writes, write only new names, and with the
    model at its healthy state settle to a steady, finite, non-negative state. Raises
    ``ValueError`` if not. ``author`` is who wrote the proposal: "worker" or "hand".
    """
    by = {"worker": "by the worker", "hand": "by hand"}[author]
    claims = claim if isinstance(claim, list) else [claim]  # the claims it is written for
    slug = re.sub(r"[^a-z0-9]+", "-", proposal["name"].lower()).strip("-")
    component_id = slug if slug.startswith(f"{prefix}-") else f"{prefix}-{slug}"
    if records.versions(root, "components", component_id):
        raise ValueError(f"a component {component_id} already exists")
    components = model_components(root, model)
    written_names = {port["name"] for c in components for port in c["outputs"]}
    text = proposal["model"].strip() + "\n"
    with tempfile.TemporaryDirectory() as directory:
        probe = Path(directory) / "probe.ant"
        probe.write_text(text)
        try:
            ids = model_ids(str(probe))
        except Exception as problem:  # Antimony and RoadRunner raise their own error types
            raise ValueError(f"the proposed model does not load: {problem}") from None
    outputs, inputs = proposal["outputs"], proposal["inputs"]
    problems = []
    if not outputs:
        problems.append("it writes nothing")
    problems += [f"input {name} is not something the model writes" for name in inputs if name not in written_names]
    problems += [f"input {name} is not a parameter of the proposed model" for name in inputs if name not in ids["parameters"]]
    problems += [f"output {port['name']} is already written by the model" for port in outputs if port["name"] in written_names]
    problems += [f"output {port['name']} is not in the proposed model" for port in outputs if port["name"] not in ids["readable"]]
    problems += [f"parameter {p['name']} is not in the proposed model" for p in proposal["parameters"] if p["name"] not in ids["parameters"]]
    if problems:
        raise ValueError("; ".join(problems))
    # A flux has to mean something beyond its equation, or no claim can be matched to it.
    fluxes = proposal.get("fluxes") or []
    definitions.check(fluxes, set(definitions.reactions(text)), {*inputs, *(port["name"] for port in outputs)})

    directory = records.record_path(root, "components", component_id, 1).parent
    directory.mkdir(parents=True)
    (directory / "v1.ant").write_text(text)
    written = records.append(root, "components", {
        "id": component_id, "name": proposal["name"][:1].upper() + proposal["name"][1:],
        "description": f"{proposal['description']}\nWritten {by}"
                       + (f" so that {', '.join(records.ref(c) for c in claims)} could be tested. " if claims else ". ")
                       + proposal["reason"],
        "written_by": author, "written_for": [records.ref(c) for c in claims],
        "model": {"file": "v1.ant", "format": "antimony", "sha256": hashlib.sha256(text.encode()).hexdigest()},
        "inputs": [{"name": name, "units": next(port["units"] for c in components for port in c["outputs"] if port["name"] == name),
                    "description": "Read from the model."} for name in inputs],
        "outputs": outputs,
        "parameters": [{**p, "basis": f"Written {by}. {p['basis']}"} for p in proposal["parameters"] if p["name"] not in inputs],
        "context": {"species": species_for(root, model), "condition": proposal["condition"]},
        "evidence": [], "created": datetime.date.today().isoformat(),
    })
    try:
        everything = [*components, written]
        late = composite.run(root, everything, duration=3650.0, interval=30.0)["healthy"]
        early = composite.run(root, everything, duration=1800.0, interval=30.0)["healthy"]
        new = [port["name"] for port in outputs]
        bad = {name: late[name] for name in new if not (late[name] == late[name] and abs(late[name]) < 1e12 and late[name] >= -1e-9)}
        drifting = {name: (early[name], late[name]) for name in new
                    if abs(late[name] - early[name]) > 0.02 * max(abs(late[name]), 1e-9)}
        if bad or drifting:
            raise ValueError(f"with the model healthy the component does not settle: not finite or negative {bad}, "
                             f"still moving {drifting}")
    except Exception as problem:
        records.append(root, "components", {**written, "adopted_as": "rejected", "description":
                                            f"{written['description']}\nRejected at validation: {problem}"})
        raise ValueError(str(problem)) from None

    actions = [{"wrote": "component", "ref": records.ref(written)}]
    for index, new_assumption in enumerate(proposal["assumptions"]):
        assumption_id = f"assume-struct-{author}-{slug}-{index + 1}"
        records.append(root, "assumptions", {
            "id": assumption_id, "claim": new_assumption["claim"], "kind": "structural", "context": written["context"],
            "applies_to": [component_id], "evidence": {"for": [], "against": []}, "alternative": new_assumption["alternative"],
            "standing": f"Written {by} with the component. {new_assumption['standing']}",
            "created": datetime.date.today().isoformat(),
        })
        actions.append({"wrote": "assumption", "ref": f"{assumption_id}@v1"})
    actions += [{"wrote": "assumption", "ref": reference} for reference in sync_parameter_assumptions(root, component_id)]
    if fluxes:
        actions.append({"wrote": "definition", "ref": records.ref(definitions.record(root, component_id, fluxes))})
    return written, actions


def add_alternative(root, model_id: str, proposal: dict) -> tuple[dict, list[dict]]:
    """Write an alternative to a component of a model, written by hand.

    ``proposal`` is what the worker's structure step would have produced, plus ``base`` (the
    component it replaces) and ``differs_by``: the structural assumption of the base that it
    drops, as an id, or as a whole assumption to record first if the base never stated it.
    """
    base = records.read(root, "components", proposal["base"])
    dropped = proposal["differs_by"]
    if isinstance(dropped, dict):
        if not records.versions(root, "assumptions", dropped["id"]):
            records.append(root, "assumptions", {
                "id": dropped["id"], "claim": dropped["claim"], "kind": "structural", "context": {},
                "applies_to": dropped["applies_to"], "evidence": {"for": [], "against": []},
                "alternative": dropped["alternative"], "standing": dropped["standing"],
                "created": datetime.date.today().isoformat(),
            })
        dropped = dropped["id"]
    return build_alternative(root, current_model(root, model_id), base, records.read(root, "assumptions", dropped),
                             proposal, author="hand")


def add_component(root, model_id: str, proposal: dict) -> tuple[dict, list[dict]]:
    """Add a component written by hand to a model. ``proposal`` is what the worker's widening step
    would have produced, plus ``claims``: ids of the claims the component was written with in view."""
    claims = [records.read(root, "claims", claim_id) for claim_id in proposal["claims"]]
    component, actions = build_component(root, current_model(root, model_id), claims, proposal, prefix=model_id, author="hand")
    updated = add_to_model(root, model_id, component, f"Added {component['id']}: {proposal['adds']}")
    return component, [*actions, {"wrote": "model", "ref": records.ref(updated)}]


def current_model(root, model) -> list[str]:
    """Component ids of the model under test. ``model`` is a list of ids, or the id of a ``models`` record."""
    if isinstance(model, str):
        return list(records.read(root, "models", model)["components"])
    return list(model)


def add_to_model(root, model_id: str, component: dict, why: str) -> dict:
    existing = records.read(root, "models", model_id)
    return records.append(root, "models", {**existing, "components": [*existing["components"], component["id"]],
                                           "note": why, "created": datetime.date.today().isoformat()})


def work_gap(root, test: dict, model, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Ask again whether a claim can be tested, now that the model is wider than when it was tried."""
    ids = current_model(root, model)
    claim = records.read_ref(root, "claims", test["compares"]["claim"])
    decision, used = decide_claim(root, claim, ids, ask=ask)
    if decision["decision"] != "test":
        return [], f"Still not testable against the wider model. {decision['reason']}", [used]
    actions = apply_claim_decision(root, claim, decision, ids)
    new_tests = [action["ref"] for action in actions if action.get("wrote") == "test"]
    records.append(root, "tests", {**records.read(root, "tests", test["id"]), "replaced_by": new_tests[-1:]})
    return actions, f"Testable now that the model is wider. {decision['reason']}", [used]


PLAN_TASK = """These claims could not be tested because the model has nothing they bear on. Propose what to
add to the model next.

Rank up to four additions by how much each would let the model be tested: how many of the listed
claims it would make testable, and how directly. Each is ONE new component of normal physiology,
small, that reads quantities the model already writes.
- name: two or three words.
- adds: the pools, fluxes or measurable consequences it would give the model, with units.
- reads: names of quantities the model already writes that it would read.
- claims: ids of the listed claims it would make testable. Only claims it would really reach.
- why: why this is the next thing to add, and what it would not cover.
Leave a claim out if it is not about how the body handles a substance or a measurable consequence
of that (study design, prevalence, inheritance, clinical practice). If nothing worth adding
remains, return no proposals and say why in note."""

WRITE_TASK = """Write the component described under "addition_to_write" so that the listed claims can be tested.
It is a component of normal physiology first; the disease or treatment in each claim must then be
expressible as a multiplier on one of its parameters or on an existing parameter of the model.
Set decision to "extend".
- It may read quantities the model already writes. List them in inputs, and declare each as a
  parameter in the Antimony with the model's healthy value as its default.
- It must not redefine anything the model already writes. Its outputs are new names.
- Keep it small: the fewest pools and fluxes that represent the mechanism. Linear kinetics unless
  a claim is itself about saturation or a threshold.
- Calibrate it so that with the model at its healthy state the new pools are at steady state, and
  start them there. Show the arithmetic in "reason".
- parameters: every parameter except the inputs, with units and an honest basis. Most will be
  guesses; say so. Do not cite sources you were not given.
- assumptions: the structural choices it makes, each as a claim, what would be true if it were
  wrong, and its standing.
- condition: one sentence on where the component is meant to hold.
- fluxes: one entry for every flux in the model, and list each readable_as among the outputs.

""" + FLUX_NOTES + "\n\n" + ANTIMONY_NOTES


def untestable(root, model_id: str | None) -> list[dict]:
    """Live tests that could not be run, for this model's share of the claims."""
    found = [test for test in records.latest(root, "tests") if test["outcome"] == "uninformative"]
    if model_id is None:
        return found
    return [test for test in found if belongs(root, {"kind": "gap", "target": records.ref(test)}, model_id)]


def decide_plan(root, tests: list[dict], model: list[str], ask=llm.ask) -> tuple[dict, dict]:
    components = model_components(root, model)
    prompt = PLAN_TASK + "\n\n" + _dump(
        model_components=[_component_brief(root, c) for c in components],
        claims_that_could_not_be_tested=[{"id": t["compares"]["claim"].rpartition("@v")[0], "statement": t["observed"]["statement"],
                                          "why_not": (t.get("uninformative_because") or "")[:260]} for t in tests][:140])
    return ask(SYSTEM, prompt, PLAN_SCHEMA, effort="high")


def decide_component(root, plan: dict, claims: list[dict], model: list[str], ask=llm.ask) -> tuple[dict, dict]:
    components = model_components(root, model)
    healthy = composite.run(root, components, duration=3650.0, interval=30.0)["healthy"]
    prompt = WRITE_TASK + "\n\n" + _dump(
        addition_to_write=plan, claims=[{"id": c["id"], "statement": c["statement"], "context": c["context"]} for c in claims],
        model_components=[_component_brief(root, c) for c in components], healthy_values_of_what_the_model_writes=healthy)
    return ask(SYSTEM, prompt, EXTEND_SCHEMA, effort="high")


def work_widen(root, model, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Add the one component that would make the most untestable claims testable, then test them."""
    ids = current_model(root, model)
    tests = untestable(root, model if isinstance(model, str) else None)
    by_claim = {t["compares"]["claim"].rpartition("@v")[0]: t for t in tests}
    plan, used = decide_plan(root, tests, ids, ask=ask)
    usage = [used]
    proposals = [p for p in plan["proposals"] if any(c in by_claim for c in p["claims"])]
    if not proposals:
        return [], f"Nothing worth adding: {plan['note']}", usage
    chosen = proposals[0]
    actions, notes, used = write_addition(root, model, chosen, by_claim, ask)
    others = "; ".join(f"{p['name']} ({len(p['claims'])} claims)" for p in proposals[1:])
    return actions, f"{chosen['why']}\nOther additions considered: {others or 'none'}.\n{notes}", [*usage, *used]


def write_addition(root, model, chosen: dict, by_claim: dict, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Write the component ``chosen`` describes, add it to the model, and test the claims it was for.

    ``chosen`` is ``{"name", "adds", "reads", "claims", "why"}``; ``by_claim`` maps a claim id to
    its untestable test.
    """
    ids, usage = current_model(root, model), []
    claims = [records.read(root, "claims", claim_id) for claim_id in chosen["claims"] if claim_id in by_claim]
    proposal, used = decide_component(root, chosen, claims, ids, ask=ask)
    usage.append(used)
    component, actions = build_component(root, ids, claims, proposal, prefix=model if isinstance(model, str) else "copper")
    if isinstance(model, str):
        updated = add_to_model(root, model, component, f"Added {component['id']}: {chosen['adds']}")
        actions.append({"wrote": "model", "ref": records.ref(updated)})
    wider = [*ids, component["id"]]
    for claim in claims:
        try:
            decision, used = decide_claim(root, claim, wider, ask=ask)
            usage.append(used)
            tested = apply_claim_decision(root, claim, decision, wider)
        except (KeyError, ValueError, llm.Declined) as problem:
            actions.append({"rejected": "test", "claim": records.ref(claim), "why": f"{type(problem).__name__}: {problem}"[:300]})
            continue
        actions += tested
        new = [action["ref"] for action in tested if action.get("wrote") == "test"]
        old = by_claim[claim["id"]]
        if new and records.read_ref(root, "tests", new[-1])["id"] != old["id"]:
            records.append(root, "tests", {**records.read(root, "tests", old["id"]), "replaced_by": new[-1:]})
    return actions, proposal["reason"], usage


# --- what the model lacks ----------------------------------------------------

NEEDS_TASK = """These claims could not be tested because the model lacks something. Sort each claim by the ONE
thing whose absence stops it being tested, so that claims waiting on the same thing can be counted
together and the most-wanted addition built first.

For each claim give "need": the id of a listed need if that is what it waits on, or a new need.
A new need has:
- name: two to four words, the thing itself ("chelator treatment", "kidney copper handling",
  "tracer dose", "liver injury from copper"). Reuse a listed need whenever it fits; make a new
  one only when none does.
- kind: "treatment" (a drug or intervention), "tissue" (a compartment or cell type), "mechanism"
  (a process or regulation in a tissue the model has), "readout" (a measured quantity the model
  could compute from what it has, in other units or as a derived value), "tracer" (labelled doses
  and their kinetics), "population" (how often something occurs, or how values spread, across
  people: tested by many simulated people who differ), "pharmacokinetic" (a drug's own absorption and clearance), "knowledge" (a fact about a gene,
  protein or variant, checked against a knowledge graph or the model's structure, not by running
  it), or "out_of_scope".
- description: one or two sentences on what would have to be added and what it would let the
  model say.
A symptom, sign or clinical score is tested through the mechanism that leads to it, from the
state of a tissue to damage to the finding. Sort such a claim under that mechanism (kind
"mechanism"), naming the chain; do not sort it as a bare statistical link between a level and an
outcome. The library is not limited to one kind of model. Use "out_of_scope" only for a claim that no
model could test: how a study was run, adverse events, advice to patients. Give out-of-scope
claims one need per reason, not one each.
Use only claim ids from the list."""

NEEDS_SCHEMA = _object(["sorted", "note"], sorted={"type": "array", "items": _object(
    ["claim", "need", "name", "kind", "description"], claim=STRING, need=STRING, name=STRING,
    kind={"enum": ["treatment", "tissue", "mechanism", "readout", "tracer", "population", "pharmacokinetic",
                   "knowledge", "out_of_scope", ""]}, description=STRING)}, note=STRING)
NEEDS_BATCH = 50


def unsorted_claims(root, model_id: str) -> list[dict]:
    """Untestable tests of a model whose claim has not been sorted into a need."""
    sorted_already = {claim for need in records.latest(root, "needs") for claim in need["claims"]}
    return [test for test in untestable(root, model_id) if test["compares"]["claim"].rpartition("@v")[0] not in sorted_already]


def sort_needs(root, model_id: str, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Sort one batch of untestable claims by what the model lacks for each."""
    batch = unsorted_claims(root, model_id)[:NEEDS_BATCH]
    known = {need["id"]: need for need in records.latest(root, "needs") if need["model"] == model_id}
    prompt = NEEDS_TASK + "\n\n" + _dump(
        model_components=[{"id": c["id"], "name": c["name"], "writes": [p["name"] for p in c["outputs"]]}
                          for c in model_components(root, current_model(root, model_id))],
        needs=[{"id": n["id"], "name": n["name"], "kind": n["kind"], "description": n["description"]} for n in known.values()],
        claims=[{"id": t["compares"]["claim"].rpartition("@v")[0], "statement": t["observed"]["statement"],
                 "why_not": (t.get("uninformative_because") or "")[:300]} for t in batch])
    decision, used = ask(SYSTEM, prompt, NEEDS_SCHEMA, effort="medium")
    wanted = {t["compares"]["claim"].rpartition("@v")[0] for t in batch}
    grouped: dict[str, dict] = {}
    for item in decision["sorted"]:
        if item["claim"] not in wanted:
            continue
        if item["need"] in known:
            need_id, fields = item["need"], known[item["need"]]
        elif item["name"] and item["kind"]:
            need_id = f"need-{model_id}-" + re.sub(r"[^a-z0-9]+", "-", item["name"].lower()).strip("-")
            fields = known.get(need_id) or {"name": item["name"], "kind": item["kind"], "description": item["description"], "claims": []}
        else:
            continue
        grouped.setdefault(need_id, {**fields, "new": []})["new"].append(item["claim"])
        wanted.discard(item["claim"])
    actions = []
    for need_id, group in grouped.items():
        written = records.append(root, "needs", {
            "id": need_id, "name": group["name"], "kind": group["kind"], "description": group["description"],
            "claims": sorted({*group["claims"], *group["new"]}), "model": model_id, "created": datetime.date.today().isoformat()})
        actions.append({"wrote": "need", "ref": records.ref(written), "claims": len(written["claims"])})
    return actions, decision["note"], [used]


def decide_by_hand(root, decisions: dict) -> list[dict]:
    """Apply decisions a person made about claims, in place of the worker's deciding step.

    ``decisions`` has ``assumptions`` (bridging assumptions to record first, each with id, claim,
    alternative, standing) and ``claims``: for each, the claim id and either a test ``spec`` or
    ``untestable`` with the reason. A claim's earlier untestable test is retired in favour of a new
    test, as when the worker re-asks a claim. ``replaces`` names an earlier test of the claim whose
    mapping the new spec corrects; it is retired in favour of the new one too. Each decision is recorded as an item of work done by
    hand, so the record shows who decided.
    """
    for assumption in decisions.get("assumptions") or []:
        if not records.versions(root, "assumptions", assumption["id"]):
            records.append(root, "assumptions", {
                "id": assumption["id"], "claim": assumption["claim"], "kind": "bridging", "context": {}, "applies_to": [],
                "evidence": {"for": [], "against": []}, "alternative": assumption["alternative"],
                "standing": f"Written by hand. {assumption['standing']}", "created": datetime.date.today().isoformat()})
    done = []
    for decision in decisions["claims"]:
        claim = records.read(root, "claims", decision["claim"])
        earlier = [t for t in records.latest(root, "tests") if t["compares"]["claim"].rpartition("@v")[0] == claim["id"]
                   and (t["outcome"] == "uninformative" or t["id"] == decision.get("replaces"))]
        target = records.ref(earlier[0]) if earlier else records.ref(claim)
        actions = []
        if "spec" in decision:
            test = run_test(root, {**decision["spec"], "claim": claim["id"]})
            actions.append({"wrote": "test", "ref": records.ref(test), "outcome": test["outcome"]})
            for old in earlier:
                if old["id"] != test["id"]:
                    records.append(root, "tests", {**records.read(root, "tests", old["id"]), "replaced_by": [records.ref(test)]})
        item = {"category": 5, "kind": "gap" if earlier else "claim", "target": target, "score": 0, "why": "Decided by hand."}
        stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
        done.append(records.append(root, "work", {
            "id": f"work-{stamp}-{fingerprint(item)}", "item": item, "fingerprint": fingerprint(item), "actions": actions,
            "notes": "Decided by hand. " + (decision.get("untestable") or decision["spec"]["mapping"]),
            "llm": {"calls": 0, "cost_usd": 0, "models": []}, "run": run_metadata()}))
    return done


def waiting_on(root, need_ids: list[str]) -> set[str]:
    """Refs of the untestable tests whose claims wait on these needs."""
    claims = {claim for need_id in need_ids for claim in records.read(root, "needs", need_id)["claims"]}
    return {records.ref(test) for test in records.latest(root, "tests")
            if test["outcome"] == "uninformative" and test["compares"]["claim"].rpartition("@v")[0] in claims}


def work_need(root, need: dict, model, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Write the component a need describes and test the claims that were waiting on it."""
    by_claim = {t["compares"]["claim"].rpartition("@v")[0]: t for t in untestable(root, need["model"])}
    chosen = {"name": need["name"], "adds": need["description"], "reads": [], "why": need["description"],
              "claims": [claim for claim in need["claims"] if claim in by_claim][:40]}
    if not chosen["claims"]:
        return [], "None of its claims is still untestable.", []
    return write_addition(root, model, chosen, by_claim, ask)


# --- reviewing a test against its claim --------------------------------------

REVIEW_TASK = """A test must check one claim. Decide whether this test does.

The test is attached to one claim, which is one proposition drawn from the passage. The passage's
other claims are listed too. Look at what the comparison actually checks.
- verdict "single": the comparison checks only what its own claim says. Leave parts empty.
- verdict "bundled": the comparison also checks something another claim of the passage says (for
  example a range whose one bound comes from a different clause), or it checks a different claim
  from the one it is attached to. Then give one part for each claim the comparison checks, with
  that claim's id and the comparison that tests that claim alone. The simulated conditions and the
  observable stay the same; only the claim and the comparison change.
  - kind "direction": expected is increased, decreased or unchanged, perturbed arm against healthy.
  - kind "ratio_range": low and high bound the perturbed/healthy ratio; leave one null for a
    one-sided bound such as "less than 4.8".
  - kind "value_range": low and high bound one arm's value; give arm.
  - reading: which words of that claim were read as this comparison.
  - could_have_disagreed: whether this model could have failed this part.
Keep the numbers of the original comparison, including any margin it left: if the original bound
was 4.8 to stay clear of 4.875, the part that inherits that bound keeps 4.8.
Use only claim ids from the list."""


def review_groups(root) -> list[list[dict]]:
    """Live tests of claims that share a passage with other claims, grouped where they are the same
    comparison run against different models."""
    groups: dict[str, list[dict]] = {}
    for test in records.latest(root, "tests"):
        claim = records.read_ref(root, "claims", test["compares"]["claim"])
        if not test["prediction"] or not claim.get("passage"):
            continue
        if len(passages.claims_of(root, claim["passage"].rpartition("@v")[0])) < 2:
            continue
        spec = test["run"]["inputs"]["spec"]
        key = json.dumps([claim["id"], spec["conditions"].get("duration_days") and float(spec["conditions"]["duration_days"]),
                          [composite.setting_text(m) for m in [*(spec["conditions"].get("reference") or []),
                                                               *(spec["conditions"].get("perturbation") or [])]],
                          {k: v for k, v in spec["comparison"].items() if k != "reading"}], sort_keys=True, default=str)
        groups.setdefault(key, []).append(test)
    return list(groups.values())


def decide_review(root, test: dict, ask=llm.ask) -> tuple[dict, dict]:
    claim = records.read_ref(root, "claims", test["compares"]["claim"])
    passage = records.read_ref(root, "passages", claim["passage"])
    spec = test["run"]["inputs"]["spec"]
    prompt = REVIEW_TASK + "\n\n" + _dump(
        passage=passage["text"],
        claims_of_the_passage=[{"id": c["id"], "statement": c["statement"], "span": c.get("span")}
                               for c in passages.claims_of(root, passage["id"])],
        test={"attached_to_claim": claim["id"], "conditions": spec["conditions"], "comparison": spec["comparison"],
              "model_gave": test["prediction"], "outcome": test["outcome"]})
    return ask(SYSTEM, prompt, REVIEW_SCHEMA, model="sonnet", effort="medium")


def apply_review(root, test: dict, decision: dict) -> list[dict]:
    """Replace a test that checks several claims with one test per claim."""
    if decision["verdict"] == "single":
        return []
    claim = records.read_ref(root, "claims", test["compares"]["claim"])
    siblings = {c["id"] for c in passages.claims_of(root, claim["passage"].rpartition("@v")[0])}
    unknown = [part["claim"] for part in decision["parts"] if part["claim"] not in siblings]
    if unknown or not decision["parts"]:
        raise ValueError(f"a bundled review needs parts naming claims of the passage; got {unknown or 'none'}")
    old = test["run"]["inputs"]["spec"]
    fields = {"direction": ("expected",), "ratio_range": ("low", "high"), "value_range": ("arm", "low", "high")}
    written = []
    for part in decision["parts"]:
        comparison = {"kind": part["kind"], "observable": old["comparison"]["observable"],
                      **{field: part[field] for field in fields[part["kind"]]},
                      **({"tolerance": old["comparison"].get("tolerance", TOLERANCE)} if part["kind"] == "direction" else {}),
                      "reading": part["reading"]}
        _check_comparison(comparison)
        written.append(run_test(root, {**json.loads(json.dumps(old)), "claim": part["claim"], "comparison": comparison,
                                       "could_have_disagreed": part["could_have_disagreed"]}))
    refs = [records.ref(new) for new in written]
    records.append(root, "tests", {**records.read(root, "tests", test["id"]), "replaced_by": refs})
    disagreeing = [records.ref(new) for new in written if new["outcome"] == "disagrees_unresolved"]
    for resolution in records.latest(root, "resolutions"):
        if any(reference.rpartition("@v")[0] == test["id"] for reference in resolution["tests"]):
            added = [reference for reference in disagreeing if reference not in resolution["tests"]]
            if added:
                records.append(root, "resolutions", {**resolution, "tests": [*resolution["tests"], *added]})
    return [{"replaced": records.ref(test), "outcome_before": test["outcome"],
             "with": [{"test": records.ref(new), "claim": new["compares"]["claim"], "outcome": new["outcome"]}
                      for new in written]}]


def review_tests(root, ask=llm.ask):
    """Review every live test against its claim; the same comparison run against several models is
    judged once and the verdict applied to each run."""
    for group in review_groups(root):
        try:
            decision, _ = decide_review(root, group[0], ask=ask)
        except llm.Declined as problem:
            yield group[0], {"verdict": "not reviewed", "note": f"Declined by the model's safeguards: {problem}"}, []
            continue
        for test in group:
            try:
                actions = apply_review(root, test, decision)
            except (KeyError, ValueError) as problem:
                # An answer that names a claim the passage does not have. Leave the test as it is.
                yield test, {**decision, "verdict": "not applied", "note": f"{type(problem).__name__}: {problem}"}, []
                continue
            yield test, decision, actions


# --- alternative -------------------------------------------------------------

# --- conflict ----------------------------------------------------------------

PROPOSE_TASK = """This test disagrees with its claim. Propose up to three ways to resolve it.

- kind "change": a change to the normal model. Each entry in changes is either a new parameter value
  (component, parameter, value; leave replace and with null) or a swap to a recorded alternative
  component (replace, with; leave the others null). Several entries are applied together.
- kind "explanation": the model is right to stand. The comparison is what is off: the source's
  setting does not map onto the model the way the test assumed, or the data cannot be compared.
  Give the ids of the assumptions that account for it and leave changes empty.
- kind "cause": the model is wrong here, an assumption it rests on is why, and none of the
  available changes fixes it. Give the ids of the assumptions at fault and leave changes empty.
  This records the cause and keeps the conflict open; it does not settle it.
Every proposed change will be re-run against all stored tests before anything is decided.
data_needed: the measurement that would decide between your candidates, stated as a quantity in a
context, not as a topic."""

DECIDE_TASK = """Here are the candidates with the regression report for each proposed change: which stored
tests it would leave unchanged, newly agreeing or newly disagreeing.

Choose one candidate to accept by its index, or -1 to leave them all open.
- Accept a change only if the regression supports it and the change is to the right thing. A
  parameter change that makes a test agree while the structural assumption behind the misfit stays
  in place should be left open or passed over for the structural change.
- Accept an explanation only if the model is right to stand and the assumption accounts for the
  misfit. If the assumption named is itself what is wrong with the model, that is a cause, not an
  explanation.
- Accepting a cause records which assumptions are at fault. The conflict stays open.
- Leaving the conflict open is a fine answer when the evidence does not separate the candidates."""


def propose_resolutions(root, test: dict, ask=llm.ask) -> tuple[dict, dict]:
    components = records.latest(root, "components")
    used = {reference.rpartition("@v")[0] for reference in test["compares"]["model"]}
    relevant = [c for c in components if c["id"] in used or c.get("alternative_to") in used]
    prompt = PROPOSE_TASK + "\n\n" + _dump(
        test={key: test[key] for key in ("id", "compares", "context", "prediction", "observed", "method", "outcome",
                                         "assumptions")},
        components_and_alternatives=[_component_brief(root, c) for c in relevant],
        assumptions=_assumption_briefs(root, components=used, named=test["assumptions"]),
        # Only tests of the same model that share a component with this one, nearest first: the same
        # observable, then the rest. Runs against alternatives and untestable claims are left out.
        other_tests=[{"test": records.ref(t), "observable": t["prediction"]["observable"],
                      "expected": t["observed"]["expected"], "outcome": t["outcome"],
                      "conditions": t["context"]["conditions"]}
                     for t in sorted((t for t in records.latest(root, "tests")
                                      if t["prediction"] and t["id"] != test["id"]
                                      and {r.rpartition("@v")[0] for r in t["compares"]["model"]} <= used),
                                     key=lambda t: (t["prediction"]["observable"] != test["prediction"]["observable"],
                                                    t["id"]))[:MAX_OTHER_TESTS]])
    return ask(SYSTEM, prompt, PROPOSE_SCHEMA)


def _proposal(test: dict, index: int, candidate: dict) -> dict:
    changes = [{"replace": c["replace"], "with": c["with"]} if c["replace"] else
               {"component": c["component"], "parameter": c["parameter"], "value": c["value"]}
               for c in candidate["changes"]]
    digest = hashlib.sha1(json.dumps(changes, sort_keys=True).encode()).hexdigest()[:6]
    return {"id": f"proposal-worker-{test['id']}-{digest}", "reason": candidate["reason"], "changes": changes}


def regress_candidates(root, test: dict, candidates: list[dict]) -> list[dict]:
    """Regress each proposed change. Returns one entry per candidate, with its report or the error."""
    evaluated = []
    for index, candidate in enumerate(candidates):
        entry = {"index": index, **candidate}
        if candidate["kind"] == "change":
            entry["proposal"] = _proposal(test, index, candidate)
            try:
                report = regress(root, entry["proposal"])
            except (KeyError, ValueError) as error:  # the candidate named something that does not exist
                entry["invalid"] = str(error)
            else:
                entry["regression"] = records.ref(report)
                entry["report"] = {"summary": report["summary"], "tests": report["tests"]}
        evaluated.append(entry)
    return evaluated


def decide_resolution(test: dict, evaluated: list[dict], ask=llm.ask) -> tuple[dict, dict]:
    shown = [{key: value for key, value in entry.items() if key != "proposal"} for entry in evaluated]
    prompt = DECIDE_TASK + "\n\n" + _dump(
        test={key: test[key] for key in ("id", "prediction", "observed", "outcome")}, candidates=shown)
    return ask(SYSTEM, prompt, DECIDE_SCHEMA)


def apply_resolution(root, test: dict, evaluated: list[dict], choice: int, reason: str) -> list[dict]:
    """Record every candidate as a resolution; apply and accept the chosen one."""
    if choice >= len(evaluated) or (choice >= 0 and "invalid" in evaluated[choice]):
        raise ValueError(f"choice {choice} is not a usable candidate")
    actions = []
    # The chosen one last: accepting a change moves the test's result, and the other candidates are explanations of
    # the disagreement as it stands, which the check on a resolution reads from the test.
    for entry in sorted(evaluated, key=lambda entry: entry.get("index") == choice):
        if "invalid" in entry:
            actions.append({"rejected": "candidate", "index": entry["index"], "why": entry["invalid"]})
            continue
        chosen = entry["index"] == choice
        resolution = {
            "id": f"resolution-{test['id']}-{entry['index']}-"
                  f"{hashlib.sha1(entry['reason'].encode()).hexdigest()[:6]}",
            "tests": [records.ref(test)],
            "status": "accepted" if chosen else "candidate",
            "reason": f"{entry['reason']}\nDecision: {reason}" if chosen else entry["reason"],
        }
        if entry["kind"] == "change":
            resolution["decision"] = "changes_model"
            resolution["regression"] = entry["regression"]
            if chosen:
                change = accept(root, entry["proposal"])
                resolution["new_versions"] = change["new_versions"]
                resolution["regression"] = change["regression"]
                actions.append({"wrote": "change", "ref": records.ref(change), "new_versions": change["new_versions"],
                                "reconciled": change["reconciled"]})
        else:
            resolution["decision"] = "cause_identified" if entry["kind"] == "cause" else "model_unchanged"
            resolution["assumptions"] = entry["assumptions"]
        written = resolve(root, resolution)
        actions.append({"wrote": "resolution", "ref": records.ref(written), "status": written["status"],
                        "decision": written["decision"]})
    return actions


# --- assumption --------------------------------------------------------------

REQUEST_TASK = """This assumption carries weight in the library and little has tested it. State the data that
would test it, as a request for a quantity in a context: analyte or process, matrix or cell type,
species, condition and range. Then give at most two PubMed queries likely to find papers reporting
that quantity. A query is search terms, not a sentence."""

EXTRACT_TASK = """From these abstracts, extract statements that bear on the data request below.

- quote: one sentence or clause copied exactly from the abstract, character for character. It is
  checked against the abstract and dropped if it does not match.
- At most six statements in all; choose the ones that bear most directly.
- Prefer statements that report a quantity, a direction of change or a measured dependence.
- evidence_source: HUMAN_CLINICAL, MODEL_ORGANISM, IN_VITRO, COMPUTATIONAL, or OTHER for reviews.
- organism: the species or cell system as the abstract names it, or "not stated".
- relevance: one sentence on how the statement bears on the request.
Return an empty list if nothing in the abstracts bears on the request, and say why in note."""


def decide_request(root, assumption: dict, ask=llm.ask) -> tuple[dict, dict]:
    view = records.assumption_view(root, assumption["id"])
    prompt = REQUEST_TASK + "\n\n" + _dump(
        assumption=assumption, tests_that_bore_on_it=view["coverage"],
        components=[_component_brief(root, records.read(root, "components", component_id))
                    for component_id in assumption["applies_to"]])
    return ask(SYSTEM, prompt, REQUEST_SCHEMA)


FULLTEXT_TASK = """From this paper's full text, extract what it measured that bears on the data request below.

The text is given as lines. A table has been rendered one row per line, as
"Table N (caption) :: row :: column = value; column = value".
- quote: ONE whole line, or one sentence from a line, copied exactly, character for character. It
  is checked against the text and dropped if it does not match. For a table, quote the whole line.
- Prefer measured quantities: values with units, group comparisons, time courses, dose responses.
  A table line that reports the quantity in a control group and a patient or treated group is the
  best thing you can find.
- evidence_source: HUMAN_CLINICAL, MODEL_ORGANISM, IN_VITRO, COMPUTATIONAL, or OTHER.
- organism: the species or system, as the paper names it.
- relevance: one sentence on how it bears on the request, naming units and groups.
- At most eight. Return an empty list if the paper reports nothing that bears on the request, and
  say why in note."""


def decide_fulltext(need: str, pmid: str, title: str, text: str, ask=llm.ask) -> tuple[dict, dict]:
    answer, used = ask(SYSTEM, FULLTEXT_TASK + "\n\n" + _dump(data_request=need, paper={"pmid": pmid, "title": title})
                       + "\n\n## full text\n" + text, EXTRACT_SCHEMA, model="sonnet", effort="low")
    for item in answer["claims"]:
        item["pmid"] = pmid
    return answer, used


def read_fulltexts(need: str, articles: list[dict], limit: int = 2, ask=llm.ask) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Read the open-access full text of up to ``limit`` of the articles.

    Returns the searches made, the papers read (as ``{pmid, title, abstract}`` with the
    rendered full text standing in for the abstract), what was extracted, and usage.
    """
    searches, papers, extracted, usage = [], [], [], []
    for article in articles:
        if len(papers) >= limit:
            break
        pmcid = pubmed.pmc_id(article["pmid"])
        text = pubmed.fulltext(pmcid) if pmcid else None
        searches.append({"source": "PMC full text", "query": f"PMID:{article['pmid']}", "matches": int(bool(text)),
                         "read": [f"PMC{pmcid}"] if text else []})
        if not text:
            continue
        answer, used = decide_fulltext(need, article["pmid"], article["title"], text, ask=ask)
        usage.append(used)
        papers.append({"pmid": article["pmid"], "title": article["title"], "abstract": passages.squash(text), "pmcid": pmcid})
        extracted.extend(answer["claims"])
    return searches, papers, extracted, usage


def decide_extraction(need: str, articles: list[dict], ask=llm.ask) -> tuple[dict, dict]:
    # Copying sentences out of abstracts needs little reasoning, and the default model took a
    # quarter of an hour over five abstracts. A faster model at low effort does it in seconds.
    return ask(SYSTEM, EXTRACT_TASK + "\n\n" + _dump(data_request=need, abstracts=articles), EXTRACT_SCHEMA,
               model="sonnet", effort="low")


def _squash(text: str) -> str:
    return " ".join(text.split())


def apply_extraction(root, assumption: dict, need: str, searches: list[dict], articles: list[dict],
                     extraction: dict, fulltexts: list[dict] = (), from_fulltext: list[dict] = ()) -> list[dict]:
    """Keep the extracted quotes that are verbatim in their source, as passages; record the request.

    ``fulltexts`` are papers whose full text was read and ``from_fulltext`` what was
    extracted from them; those quotes are checked against the full text.
    """
    by_pmid = {article["pmid"]: article for article in articles}
    full = {paper["pmid"]: paper for paper in fulltexts}
    tagged = [(item, by_pmid.get(item["pmid"]), "PubMed abstract") for item in extraction["claims"]]
    tagged += [(item, full.get(item["pmid"]), "PMC full text") for item in from_fulltext]
    actions, kept, rejected = [], [], []
    context = {key: assumption["context"][key] for key in ("cell_types", "anatomy", "genes")
               if key in assumption["context"]}
    for item, article, resource in tagged:
        quote = passages.squash(item["quote"])
        where = "abstract" if resource == "PubMed abstract" else "full text"
        if article is None or quote not in article["abstract"]:
            rejected.append({"pmid": item["pmid"], "quote": quote,
                             "why": f"no such {where} was fetched" if article is None else f"not verbatim in the {where}"})
            continue
        source = item["evidence_source"]
        bridge, new = passages.bridging_assumption(
            root, source, f"the subject of {assumption['id']}", "literature search",
            species_for(root, assumption["applies_to"]),
            assumption["id"].removeprefix("assume-"), {"requested_for": assumption["id"]},
            f"Unexamined. Written when literature found for {assumption['id']} was tagged {source}.")
        if new:
            actions.append({"wrote": "assumption", "ref": f"{bridge}@v1"})
        passage, status = passages.add_passage(
            root, quote, {"reference": f"PMID:{item['pmid']}", "title": article["title"]},
            {"resource": resource, "request": need, "requested_for": assumption["id"],
             "evidence_source": source, "organism": item["organism"], "relevance": item["relevance"],
             **({"pmcid": f"PMC{article['pmcid']}", "where": "table" if quote.startswith("Table") else "text"}
                if resource == "PMC full text" else {}),
             "explanation": ("Found by a search made for an assumption and selected by the worker from the paper's "
                             "open-access full text." if resource == "PMC full text" else
                             "Found by a search made for an assumption and selected by the worker from the abstract; "
                             "the paper itself was not read.")
                            + " Context terms are those of the assumption, not terms read from the paper."},
            {**context, "species": HUMAN if source == "HUMAN_CLINICAL" else None,
             **({"model": home["id"]} if (home := model_for(root, assumption["applies_to"])) else {})},
            [bridge] if bridge else [])
        kept.append(records.ref(passage))
        if status != "unchanged":
            actions.append({"wrote": "passage", "ref": records.ref(passage)})

    digest = hashlib.sha1(f"{records.ref(assumption)}|{need}".encode()).hexdigest()[:8]
    request = records.append(root, "requests", {
        "id": f"request-{digest}", "for": records.ref(assumption), "need": need, "searches": searches,
        "claims": [], "passages": kept, "rejected": rejected, "found": bool(kept),
        "created": datetime.date.today().isoformat(),
    })
    actions.append({"wrote": "request", "ref": records.ref(request), "found": request["found"],
                    "note": extraction["note"]})
    return actions


def seek_data(root, assumption: dict, ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """State the data that would test an assumption, search for it, and store what is found."""
    request, used = decide_request(root, assumption, ask=ask)
    usage = [used]
    searches, articles = search_literature(request["pubmed_queries"])
    extraction = {"claims": [], "note": "No abstracts were found."}
    if articles:
        extraction, used = decide_extraction(request["need"], articles, ask=ask)
        usage.append(used)
    more, papers, from_fulltext, used = read_fulltexts(request["need"], articles, ask=ask)
    usage.extend(used)
    actions = apply_extraction(root, assumption, request["need"], [*searches, *more], articles, extraction, papers, from_fulltext)
    return actions, request["need"], usage


HYPOTHESIS_TASK = """A test disagrees with the model and the cause has been identified, but nothing fixes it yet. The
reasoning below names or implies hypotheses about what the model is missing. Draw them out so
each can be pursued: data sought for it, and a structure written for it.

Give at most three, the ones most likely to explain the misfit. For each:
- component: the id of the component of the model whose structure it concerns.
- claim: what the model assumes now that the hypothesis denies, as one plain sentence.
- alternative: the hypothesis, stated as what would be true instead and what it would change in
  the model's behaviour. Name direction where the reasoning gives one; say it is open where not.
- decides: the measurement that would tell the two apart: analyte or process, tissue or cell
  type, species, condition.
- restates: the id of a listed assumption if the hypothesis is the alternative that assumption
  already records; otherwise an empty string.
Include hypotheses the reasoning set aside for lack of evidence: finding that evidence is the
point. Leave out anything that is only about how the test was mapped. Return none if the
reasoning contains no hypothesis about the model."""

HYPOTHESIS_SCHEMA = _object(["hypotheses", "note"], hypotheses={"type": "array", "items": _object(
    ["component", "claim", "alternative", "decides", "restates"], component=STRING, claim=STRING, alternative=STRING,
    decides=STRING, restates=STRING)}, note=STRING)


def decide_hypotheses(root, resolution: dict, model: list[str], ask=llm.ask) -> tuple[dict, dict]:
    tests = [records.read_ref(root, "tests", reference) for reference in resolution["tests"]]
    others = [r for r in records.latest(root, "resolutions") if r["id"] != resolution["id"] and set(r["tests"]) & set(resolution["tests"])]
    prompt = HYPOTHESIS_TASK + "\n\n" + _dump(
        reasoning=resolution["reason"], other_candidates_considered=[r["reason"] for r in others][:6],
        tests=[{key: test[key] for key in ("id", "context", "prediction", "observed")} for test in tests],
        model_components=[_component_brief(root, c) for c in model_components(root, model)],
        assumptions=_assumption_briefs(root, kinds=("structural",), components=set(model), named=resolution["assumptions"]))
    return ask(SYSTEM, prompt, HYPOTHESIS_SCHEMA, effort="high")


def work_hypotheses(root, resolution: dict, model: list[str], ask=llm.ask) -> tuple[list[dict], str, list[dict]]:
    """Turn the hypotheses in a resolution's reasoning into assumptions, and seek data for each.

    Each new hypothesis becomes a structural assumption on the component it concerns, blamed for
    the misfit, so the queue then offers it for a structure to be written. A hypothesis an
    existing assumption already records is not written again; data is sought for that one.
    """
    decision, used = decide_hypotheses(root, resolution, model, ask=ask)
    usage, actions, raised = [used], [], []
    digest = resolution["tests"][0].rpartition("@v")[0].removeprefix("test-")
    for index, hypothesis in enumerate(decision["hypotheses"][:3]):
        if hypothesis["restates"] and records.versions(root, "assumptions", hypothesis["restates"]):
            assumption = records.read(root, "assumptions", hypothesis["restates"])
        elif hypothesis["component"] not in model:
            actions.append({"rejected": "hypothesis", "why": f"{hypothesis['component']} is not a component of the model"})
            continue
        else:
            component = records.read(root, "components", hypothesis["component"])
            assumption = records.append(root, "assumptions", {
                "id": f"assume-hypothesis-{digest}-{index + 1}", "claim": hypothesis["claim"], "kind": "structural",
                "context": component["context"], "applies_to": [component["id"]], "evidence": {"for": [], "against": []},
                "alternative": hypothesis["alternative"],
                "standing": f"Raised from {records.ref(resolution)} as a possible cause of the misfit. Untested. "
                            f"Data that would decide: {hypothesis['decides']}",
                "raised_by": records.ref(resolution), "created": datetime.date.today().isoformat(),
            })
            actions.append({"wrote": "assumption", "ref": records.ref(assumption)})
        raised.append(assumption["id"])
        try:
            found, _, used = seek_data(root, assumption, ask)
        except (urllib.error.URLError, llm.Declined) as problem:
            actions.append({"rejected": "search", "for": assumption["id"], "why": f"{type(problem).__name__}: {problem}"[:200]})
            continue
        usage.extend(used)
        actions += found
    new = sorted(set(raised) - set(resolution["assumptions"]))
    if new:
        updated = records.append(root, "resolutions", {**resolution, "assumptions": [*resolution["assumptions"], *new],
                                                       "created": datetime.date.today().isoformat()})
        actions.append({"wrote": "resolution", "ref": records.ref(updated), "status": updated["status"], "decision": updated["decision"]})
    return actions, decision["note"], usage


def search_literature(queries: list[str], per_query: int = 5) -> tuple[list[dict], list[dict]]:
    searches, pmids = [], []
    for query in queries:
        found = pubmed.search(query, per_query)
        searches.append({"source": "PubMed", "query": query, "matches": found["count"], "read": found["pmids"]})
        pmids.extend(pmid for pmid in found["pmids"] if pmid not in pmids)
    return searches, [article for article in pubmed.fetch(pmids) if article["abstract"]]


# --- the loop ----------------------------------------------------------------

def fingerprint(item: dict) -> str:
    """Identifies an item in its current state; it changes when the counts in ``why`` do."""
    return hashlib.sha1(f"{item['kind']}|{item['target']}|{item['why']}".encode()).hexdigest()[:12]


def default_model(root) -> str | None:
    """The model that untagged records belong to: the first one the library had."""
    models = sorted(records.latest(root, "models"), key=lambda m: (records.read(root, "models", m["id"], 1)["created"], m["id"]))
    return models[0]["id"] if models else None


def belongs(root, item: dict, model_id: str) -> bool:
    """Whether a queue item is work for this model.

    Passages, claims and the tests of those claims carry the model they were gathered
    for in their context; ones with no tag belong to the library's first model.
    Assumptions and alternatives belong to the model whose components they concern.
    """
    components = set(records.read(root, "models", model_id)["components"])
    first = default_model(root) == model_id

    def tagged(context):
        return context.get("model") == model_id if context.get("model") else first

    if item["kind"] in ("widen", "sort"):
        return item["target"].rpartition("@v")[0] == model_id
    if item["kind"] == "need":
        return records.read_ref(root, "needs", item["target"])["model"] == model_id
    if item["kind"] == "hypothesis":
        resolution = records.read_ref(root, "resolutions", item["target"])
        return tagged(records.read_ref(root, "tests", resolution["tests"][0])["context"]["source_context"])
    record = records.read_ref(root, {"passage": "passages", "claim": "claims", "gap": "tests", "conflict": "tests",
                                     "assumption": "assumptions", "structure": "assumptions",
                                     "alternative": "components"}[item["kind"]], item["target"])
    if item["kind"] in ("passage", "claim"):
        return tagged(record["context"])
    if item["kind"] in ("gap", "conflict"):
        return tagged(record["context"]["source_context"])
    if item["kind"] == "alternative":
        return record["alternative_to"] in components
    return bool(components & set(record["applies_to"])) or (not record["applies_to"] and first)


def next_item(root, kinds=None, model_id: str | None = None) -> dict | None:
    """The top queue item, of the given kinds if any, not already worked in its current state.

    Every item is worked once per target. A target names a record version, so an item
    comes back when the record changes: a conflict when its test is re-run, an
    assumption when it is revised. It does not come back because the worker's own
    output changed the counts around it.
    """
    return next((item for item in pending(root) if (not kinds or item["kind"] in kinds)
                 and (model_id is None or belongs(root, item, model_id))), None)


def pending(root, again_declined: bool = False) -> list[dict]:
    """The queue, in order, without the items already worked in their current state.

    With ``again_declined``, an item whose only outcome so far is that a model's safeguards declined it counts as not
    yet worked. That is for asking it of a different model, at the request of the person running the worker.
    """
    # An item that failed because a source could not be reached was not done and may be taken again.
    undone = ("Unavailable:", "Declined") if again_declined else ("Unavailable:",)
    worked = [work["item"] for work in records.latest(root, "work") if not work.get("error", "").startswith(undone)]
    targets = {(item["kind"], item["target"]) for item in worked if item["kind"] != "conflict"}

    def same_conflict_as_before(item) -> bool:
        # A conflict was worked for what the model then gave. A test keeps its version when the model changes, and
        # before that it was given a new version even when the number was the same; either way the conflict is the
        # same one only if the prediction is. Older work records did not note the prediction: for those it is the
        # result stored in the test version they name.
        test_id, now = item["target"].rpartition("@v")[0], item["prediction"]
        for earlier in worked:
            if earlier["kind"] == "conflict" and earlier["target"].rpartition("@v")[0] == test_id:
                then = earlier.get("prediction") or records.read_ref(root, "tests", earlier["target"], as_stored=True)["prediction"]
                if then and all(abs(then[k] - now[k]) <= 1e-6 * max(abs(now[k]), 1e-12) for k in ("healthy", "perturbed")):
                    return True
        return False

    # An alternative is listed only while its comparison is out of date, so it is always work.
    return [item for item in queue(root)
            if (not same_conflict_as_before(item) if item["kind"] == "conflict"
                else (item["kind"], item["target"]) not in targets or item["kind"] == "alternative")]


ASKED_AHEAD = ("claim", "passage")  # kinds whose questions only read the library, so several can be asked at once


def _decide(root, item: dict, model: list[str], ask) -> tuple[dict, list, list[dict]]:
    """What the model says about one claim or passage: the decision, the lines read from the paper, and usage."""
    if item["kind"] == "passage":
        decision, used = decide_split(root, records.read_ref(root, "passages", item["target"]), ask=ask)
        return decision, [], [used]
    claim = records.read_ref(root, "claims", item["target"])
    details, usage = [], []
    if re.search(r"\d", claim.get("span") or claim["statement"]):  # a claim with a number: read its conditions
        details, usage = source_details(claim, ask=ask, root=root)
    decision, used = decide_claim(root, claim, model, ask=ask, details=details)
    return decision, details, [*usage, used]


def ask_ahead(root, items: list[dict], model, ask=llm.ask, parallel: int = 8) -> dict:
    """Ask the questions of several claims or passages at once, and keep the answers for when each is done.

    Deciding what a claim says about the model takes most of a minute and only reads the library; writing the result
    takes a second and must be done one at a time. So the questions go out together and the items are then done in
    order with the answers already in hand. Each answer was given on the library as it stood when the lot was asked:
    a claim does not see the tests written for the others asked with it. A question that was declined, or not
    answered, is kept as that, and is not asked a second time.
    """
    ids = current_model(root, model)
    # Only the waiting for an answer overlaps. Putting a question together reads the library and loads models, and
    # the simulation library is not safe to load from two threads at once: it crashed the process.
    one_at_a_time = threading.Lock()

    def think(item):
        heard = []

        def listening(system, prompt, schema, **options):
            one_at_a_time.release()
            try:
                answer = ask(system, prompt, schema, **options)
            except (urllib.error.URLError, llm.Unanswered, llm.Declined) as problem:
                heard.append(problem)
                raise
            finally:
                one_at_a_time.acquire()
            heard.append(answer)
            return answer

        with one_at_a_time:
            try:
                _decide(root, item, ids, listening)
            except (KeyError, ValueError, urllib.error.URLError, llm.Unanswered, llm.Declined):
                pass  # doing the item meets the same problem, from the kept answers, and records it
        return heard

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max(1, parallel)) as pool:
        return {(item["kind"], item["target"]): heard for item, heard in zip(items, pool.map(think, items))}


def answering_from(heard: list, ask=llm.ask):
    """An ``ask`` that gives the answers kept by ``ask_ahead``, in the order they were asked, and then asks afresh."""
    kept = list(heard)

    def answer(system, prompt, schema, **options):
        if not kept:
            return ask(system, prompt, schema, **options)
        result = kept.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
    return answer


def do_item(root, item: dict, model, ask=llm.ask) -> dict:
    """Do one item and append its work record. ``model`` is component ids or the id of a models record."""
    usage, notes, actions, error = [], "", [], None
    original_model, model = model, current_model(root, model)

    def call(function, *args):
        answer, used = function(*args, ask=ask)
        usage.append(used)
        return answer

    try:
        if item["kind"] == "passage":
            decision, _, used = _decide(root, item, model, ask)
            usage.extend(used)
            notes = decision["note"]
            actions = passages.apply_split(root, records.read_ref(root, "passages", item["target"]), decision)
        elif item["kind"] == "claim":
            decision, details, used = _decide(root, item, model, ask)
            usage.extend(used)
            notes = decision["reason"]
            actions = apply_claim_decision(root, records.read_ref(root, "claims", item["target"]), decision, model, details)
        elif item["kind"] == "widen":
            actions, notes, used = work_widen(root, original_model, ask)
            usage.extend(used)
        elif item["kind"] == "gap":
            actions, notes, used = work_gap(root, records.read_ref(root, "tests", item["target"]), original_model, ask)
            usage.extend(used)
        elif item["kind"] == "structure":
            actions, notes, used = work_structure(root, records.read_ref(root, "assumptions", item["target"]), model, ask)
            usage.extend(used)
        elif item["kind"] == "alternative":
            actions = [compared(compare.compare(root, records.read_ref(root, "components", item["target"])))]
        elif item["kind"] == "conflict":
            test = records.read_ref(root, "tests", item["target"])
            proposed = call(propose_resolutions, root, test)
            evaluated = regress_candidates(root, test, proposed["candidates"])
            decided = call(decide_resolution, test, evaluated)
            notes = f"{decided['reason']}\nData that would decide: {proposed['data_needed']}"
            actions = apply_resolution(root, test, evaluated, decided["choice"], decided["reason"])
        elif item["kind"] == "assumption":
            actions, notes, used = seek_data(root, records.read_ref(root, "assumptions", item["target"]), ask)
            usage.extend(used)
        elif item["kind"] == "sort":
            actions, notes, used = sort_needs(root, item["target"].rpartition("@v")[0], ask)
            usage.extend(used)
        elif item["kind"] == "need":
            actions, notes, used = work_need(root, records.read_ref(root, "needs", item["target"]), original_model, ask)
            usage.extend(used)
        elif item["kind"] == "hypothesis":
            actions, notes, used = work_hypotheses(root, records.read_ref(root, "resolutions", item["target"]), model, ask)
            usage.extend(used)
        else:
            raise ValueError(f"unknown queue item kind {item['kind']!r}")
    except (KeyError, ValueError) as problem:
        # The decision named something that does not exist or left out something required. That is
        # an outcome of the step, not a crash: record it so the item is not retried unchanged.
        error = f"{type(problem).__name__}: {problem}"
    except (urllib.error.URLError, llm.Unanswered) as problem:
        # A source could not be reached, or the model did not answer in time. Nothing was decided,
        # so the item may be taken again later.
        error = f"Unavailable: {problem}"
    except llm.Declined as problem:
        # The model declined to answer. The item is left undone and is not asked again another way.
        error = f"Declined by the model's safeguards, and left undone: {problem}"

    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    record = {
        "id": f"work-{stamp}-{fingerprint(item)}", "item": item, "fingerprint": fingerprint(item),
        "actions": actions, "notes": notes,
        "llm": {"calls": len(usage), "cost_usd": sum(used["cost_usd"] for used in usage),
                "models": sorted({used["model"] for used in usage})},
        "run": run_metadata(),
    }
    if error:
        record["error"] = error
    return records.append(root, "work", record)


def commit_work(root, work: dict):
    """Commit the library as it stands after one item. Refuses on main."""
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True).stdout.strip()

    if git("branch", "--show-current") in ("main", "master"):
        raise RuntimeError("the worker does not commit to the main branch")
    git("add", ".")
    lines = [f"- {json.dumps(action, default=str)[:160]}" for action in work["actions"]] or ["- nothing written"]
    git("commit", "-m", f"Work {work['item']['kind']} {work['item']['target']}\n\n" + "\n".join(lines))


def work(root, model: list[str], items: int, max_usd: float | None = None, commit: bool = False, ask=llm.ask,
         kinds=None, only=None, parallel: int = 1, again_declined: bool = False):
    """Do up to ``items`` queue items, stopping early at the spending limit or an empty queue.

    ``kinds`` restricts the work to some kinds of item; the order within them is still the queue's.
    ``only`` restricts it to items with these targets, as when the claims waiting on one need are
    asked again after something was built for it.
    ``parallel`` above 1 takes claims and passages that many at a time: their questions are asked together and
    the queue is looked up once for the lot, where it was looked up before every item. Items of other kinds change
    what the queue holds, so they are still taken one at a time from a fresh queue.
    ``again_declined`` takes up items that a model's safeguards declined before (see ``pending``).
    """
    spent, tried, done = 0.0, set(), 0

    def eligible():
        return [i for i in pending(root, again_declined) if (not kinds or i["kind"] in kinds)
                and (only is None or i["target"] in only)
                and (not isinstance(model, str) or belongs(root, i, model))
                and (i["kind"], i["target"]) not in tried]

    while done < items and (max_usd is None or spent < max_usd):
        waiting = eligible()
        if not waiting:
            break
        batch = waiting[:1]
        if parallel > 1 and waiting[0]["kind"] in ASKED_AHEAD:
            batch = [i for i in waiting[:min(parallel, items - done)] if i["kind"] in ASKED_AHEAD]
        heard = ask_ahead(root, batch, model, ask, parallel) if len(batch) > 1 else {}
        for item in batch:
            tried.add((item["kind"], item["target"]))  # never the same item twice in one run, whatever happened to it
            record = do_item(root, item, model, answering_from(heard.get((item["kind"], item["target"]), []), ask))
            spent += record["llm"]["cost_usd"]
            done += 1
            if commit:
                commit_work(root, record)
            yield record
