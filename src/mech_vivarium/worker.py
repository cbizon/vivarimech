"""The worker: take the top item from the queue, do it, record the trail.

There are five kinds of work, one per kind of queue item:

- **passage**: draw the atomic claims out of a quoted passage, each tied to the words
  it rests on.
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

import datetime
import hashlib
import json
import re
import subprocess

from mech_vivarium import composite, llm, passages, pubmed, records
from mech_vivarium.changes import accept
from mech_vivarium.queue import queue
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import resolve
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

STRING, NUMBER = {"type": "string"}, {"type": "number"}
NULLABLE_STRING, NULLABLE_NUMBER = {"type": ["string", "null"]}, {"type": ["number", "null"]}


def _object(required: list[str], **properties) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


CLAIM_SCHEMA = _object(
    ["decision", "reason", "mapping", "perturbation", "duration_days", "comparison", "could_have_disagreed",
     "assumptions", "new_assumptions"],
    decision={"enum": ["test", "uninformative"]},
    reason=STRING,
    mapping=STRING,
    perturbation={"type": "array", "items": _object(["component", "parameter", "factor"], component=STRING,
                                                    parameter=STRING, factor=NUMBER)},
    duration_days=NULLABLE_NUMBER,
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


# --- what the LLM is shown ---------------------------------------------------

def _component_brief(root, component: dict) -> dict:
    return {
        "id": component["id"], "version": component["version"], "name": component["name"],
        "description": component["description"], "alternative_to": component.get("alternative_to"),
        "differs_by": component.get("differs_by"), "context": component["context"],
        "outputs": component["outputs"],
        "parameters": [{"name": p["name"], "units": p["units"],
                        "value": composite.parameter_value(root, component, p["name"]), "basis": p["basis"]}
                       for p in component["parameters"]],
    }


def _assumption_briefs(root, kinds=("structural", "bridging", "data")) -> list[dict]:
    return [{"id": a["id"], "kind": a["kind"], "claim": a["claim"], "applies_to": a["applies_to"],
             "standing": a["standing"]}
            for a in records.latest(root, "assumptions") if a["kind"] in kinds]


def _dump(**material) -> str:
    return "\n\n".join(f"## {name}\n{json.dumps(value, indent=1, default=str)}" for name, value in material.items())


# --- claim -------------------------------------------------------------------

CLAIM_TASK = """Decide whether this claim can test the model, and if so write the context for the test.
The claim is one proposition drawn from a passage. Test that proposition only; other things the
passage says are other claims with their own tests.

A test runs the model twice, a healthy arm and a perturbed arm that differs only by multipliers on
parameters, then compares one observable. Time is in days.
- decision "uninformative": the model has no observable the claim bears on, or the claim is not about
  something the model represents. Give the reason; leave perturbation empty and comparison null.
- decision "test": give the perturbation that maps the claim's setting onto the model (a disease as
  reduced transporter activity, and so on), the duration, and the comparison.
  - kind "direction": expected is increased, decreased or unchanged, perturbed arm against healthy arm.
  - kind "ratio_range": low and high bound the perturbed/healthy ratio; leave one null for a
    one-sided bound. Use only if the claim gives numbers.
  - kind "value_range": low and high bound the value of one arm, in the observable's units. Use only if
    the claim gives numbers you can convert to those units, and show the conversion in "reading".
- mapping: how the source's setting (species, patients, system, time) was mapped onto the simulation,
  and what was lost.
- reading: which words of the claim were read as this comparison.
- could_have_disagreed: whether this model could have failed this test, and why.
- assumptions: ids of existing assumptions the test invokes. Reuse an existing mapping assumption
  where one fits. Put a new one in new_assumptions only when the mapping needs an assumption that is
  not in the list."""


def decide_claim(root, claim: dict, model: list[str], ask=llm.ask) -> tuple[dict, dict]:
    components = [records.read(root, "components", component_id) for component_id in model]
    passage = records.read_ref(root, "passages", claim["passage"])["text"] if claim.get("passage") else None
    prompt = CLAIM_TASK + "\n\n" + _dump(
        claim=claim, passage_the_claim_was_drawn_from=passage, model_components=[_component_brief(root, c) for c in components],
        existing_assumptions=_assumption_briefs(root),
        earlier_tests_of_the_same_source=[
            {"claim": t["compares"]["claim"], "conditions": t["context"]["conditions"], "mapping": t["context"]["mapping"]}
            for t in records.latest(root, "tests") if t["context"]["conditions"]][:6])
    return ask(SYSTEM, prompt, CLAIM_SCHEMA)


def _check_comparison(comparison: dict):
    """A decision must give what its kind of comparison needs. A range may be one-sided."""
    kind = comparison["kind"]
    if kind == "direction" and comparison.get("expected") is None:
        raise ValueError("a direction comparison needs expected")
    if kind != "direction" and comparison.get("low") is None and comparison.get("high") is None:
        raise ValueError(f"a {kind} comparison needs a low bound, a high bound or both")
    if kind == "value_range" and comparison.get("arm") is None:
        raise ValueError("a value_range comparison needs arm")


def apply_claim_decision(root, claim: dict, decision: dict, model: list[str]) -> list[dict]:
    """Write any new assumptions the decision needs, then run and record the test."""
    actions = []
    assumptions = list(decision["assumptions"])
    for new in decision["new_assumptions"]:
        slug = re.sub(r"[^a-z0-9]+", "-", new["slug"].lower()).strip("-").removeprefix("assume-bridge-")
        assumption_id = f"assume-bridge-worker-{slug}"
        if not records.versions(root, "assumptions", assumption_id):
            records.append(root, "assumptions", {
                "id": assumption_id, "claim": new["claim"], "kind": "bridging",
                "context": {"disease": claim["context"].get("disease"), "species": HUMAN, "condition": new["condition"]},
                "applies_to": [], "evidence": {"for": [], "against": []}, "alternative": new["alternative"],
                "standing": f"Written by the worker to run a test of {records.ref(claim)}. {new['standing']}",
                "created": datetime.date.today().isoformat(),
            })
            actions.append({"wrote": "assumption", "ref": f"{assumption_id}@v1"})
        assumptions.append(assumption_id)

    spec = {"claim": claim["id"], "model": model, "mapping": decision["mapping"]}
    if decision["decision"] == "uninformative":
        spec["uninformative_because"] = decision["reason"]
    else:
        comparison = decision["comparison"]
        if comparison is None or decision["duration_days"] is None:
            raise ValueError("a test decision needs a comparison and a duration")
        duration = float(decision["duration_days"])
        fields = {"direction": ("expected",), "ratio_range": ("low", "high"), "value_range": ("arm", "low", "high")}
        spec["conditions"] = {"perturbation": decision["perturbation"], "duration_days": duration,
                              "interval_days": min(30.0, duration)}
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
                          [[m["parameter"], float(m["factor"])] for m in spec["conditions"].get("perturbation") or []],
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
        decision, _ = decide_review(root, group[0], ask=ask)
        for test in group:
            yield test, decision, apply_review(root, test, decision)


# --- alternative -------------------------------------------------------------

def run_against_alternative(root, alternative: dict) -> list[dict]:
    """Run every stored test that depends on the base component against the alternative."""
    base = alternative["alternative_to"]
    actions = []
    for test in records.latest(root, "tests"):
        spec = test["run"]["inputs"]["spec"]
        depends = {reference.rpartition("@v")[0] for reference in test["run"]["depends_on"]}
        if base not in depends or alternative["id"] in spec["model"]:
            continue
        swapped = json.loads(json.dumps(spec))
        swapped["model"] = [alternative["id"] if component_id == base else component_id for component_id in spec["model"]]
        for multiplier in swapped["conditions"].get("perturbation") or []:
            if multiplier["component"] == base:
                multiplier["component"] = alternative["id"]
        swapped["mapping"] = f"{spec['mapping']} Run against {alternative['id']} in place of {base}."
        rerun = run_test(root, swapped)
        actions.append({"wrote": "test", "ref": records.ref(rerun), "outcome": rerun["outcome"],
                        "base_test": records.ref(test), "base_outcome": test["outcome"]})
    return actions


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
        assumptions=_assumption_briefs(root),
        other_tests=[{"test": records.ref(t), "observable": (t["prediction"] or {}).get("observable"),
                      "expected": t["observed"]["expected"], "outcome": t["outcome"], "model": t["compares"]["model"],
                      "conditions": t["context"]["conditions"]}
                     for t in records.latest(root, "tests")])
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
    for entry in evaluated:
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


def decide_extraction(need: str, articles: list[dict], ask=llm.ask) -> tuple[dict, dict]:
    # Copying sentences out of abstracts needs little reasoning, and the default model took a
    # quarter of an hour over five abstracts. A faster model at low effort does it in seconds.
    return ask(SYSTEM, EXTRACT_TASK + "\n\n" + _dump(data_request=need, abstracts=articles), EXTRACT_SCHEMA,
               model="sonnet", effort="low")


def _squash(text: str) -> str:
    return " ".join(text.split())


def apply_extraction(root, assumption: dict, need: str, searches: list[dict], articles: list[dict],
                     extraction: dict) -> list[dict]:
    """Keep the extracted quotes that are verbatim in their abstract, as passages; record the request."""
    by_pmid = {article["pmid"]: article for article in articles}
    actions, kept, rejected = [], [], []
    context = {key: assumption["context"][key] for key in ("cell_types", "anatomy", "genes")
               if key in assumption["context"]}
    for item in extraction["claims"]:
        article = by_pmid.get(item["pmid"])
        quote = passages.squash(item["quote"])
        if article is None or quote not in article["abstract"]:
            rejected.append({"pmid": item["pmid"], "quote": quote,
                             "why": "no such abstract was fetched" if article is None else "not verbatim in the abstract"})
            continue
        source = item["evidence_source"]
        bridge, new = passages.bridging_assumption(
            root, source, f"the subject of {assumption['id']}", "literature search", HUMAN,
            assumption["id"].removeprefix("assume-"), {"requested_for": assumption["id"]},
            f"Unexamined. Written when literature found for {assumption['id']} was tagged {source}.")
        if new:
            actions.append({"wrote": "assumption", "ref": f"{bridge}@v1"})
        passage, status = passages.add_passage(
            root, quote, {"reference": f"PMID:{item['pmid']}", "title": article["title"]},
            {"resource": "PubMed abstract", "request": need, "requested_for": assumption["id"],
             "evidence_source": source, "organism": item["organism"], "relevance": item["relevance"],
             "explanation": "Found by a search made for an assumption and selected by the worker from the abstract; "
                            "the paper itself was not read. Context terms are those of the assumption, not terms "
                            "read from the paper."},
            {**context, "species": HUMAN if source == "HUMAN_CLINICAL" else None}, [bridge] if bridge else [])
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


def next_item(root, kinds=None) -> dict | None:
    """The top queue item, of the given kinds if any, not already worked in its current state.

    An assumption is taken again when the counts that rank it change. Anything else is
    worked once per target: a conflict comes back when its test is re-run as a new
    version, not when the worker's own candidate resolutions are added to it.
    """
    return next((item for item in pending(root) if not kinds or item["kind"] in kinds), None)


def pending(root) -> list[dict]:
    """The queue, in order, without the items already worked in their current state."""
    worked = records.latest(root, "work")
    fingerprints = {work["fingerprint"] for work in worked}
    targets = {(work["item"]["kind"], work["item"]["target"]) for work in worked}

    def done(item):
        if item["kind"] == "assumption":
            return fingerprint(item) in fingerprints
        return (item["kind"], item["target"]) in targets

    return [item for item in queue(root) if not done(item)]


def do_item(root, item: dict, model: list[str], ask=llm.ask) -> dict:
    """Do one item and append its work record."""
    usage, notes, actions, error = [], "", [], None

    def call(function, *args):
        answer, used = function(*args, ask=ask)
        usage.append(used)
        return answer

    try:
        if item["kind"] == "passage":
            passage = records.read_ref(root, "passages", item["target"])
            decision = call(decide_split, root, passage)
            notes = decision["note"]
            actions = passages.apply_split(root, passage, decision)
        elif item["kind"] == "claim":
            claim = records.read_ref(root, "claims", item["target"])
            decision = call(decide_claim, root, claim, model)
            notes = decision["reason"]
            actions = apply_claim_decision(root, claim, decision, model)
        elif item["kind"] == "alternative":
            actions = run_against_alternative(root, records.read_ref(root, "components", item["target"]))
        elif item["kind"] == "conflict":
            test = records.read_ref(root, "tests", item["target"])
            proposed = call(propose_resolutions, root, test)
            evaluated = regress_candidates(root, test, proposed["candidates"])
            decided = call(decide_resolution, test, evaluated)
            notes = f"{decided['reason']}\nData that would decide: {proposed['data_needed']}"
            actions = apply_resolution(root, test, evaluated, decided["choice"], decided["reason"])
        elif item["kind"] == "assumption":
            assumption = records.read_ref(root, "assumptions", item["target"])
            request = call(decide_request, root, assumption)
            notes = request["need"]
            searches, articles = search_literature(request["pubmed_queries"])
            extraction = call(decide_extraction, request["need"], articles) if articles else {"claims": [], "note": "No abstracts were found."}
            actions = apply_extraction(root, assumption, request["need"], searches, articles, extraction)
        else:
            raise ValueError(f"unknown queue item kind {item['kind']!r}")
    except (KeyError, ValueError) as problem:
        # The decision named something that does not exist or left out something required. That is
        # an outcome of the step, not a crash: record it so the item is not retried unchanged.
        error = f"{type(problem).__name__}: {problem}"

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
         kinds=None):
    """Do up to ``items`` queue items, stopping early at the spending limit or an empty queue.

    ``kinds`` restricts the work to some kinds of item; the order within them is still the queue's.
    """
    spent = 0.0
    for _ in range(items):
        item = next_item(root, kinds)
        if item is None or (max_usd is not None and spent >= max_usd):
            break
        record = do_item(root, item, model, ask)
        spent += record["llm"]["cost_usd"]
        if commit:
            commit_work(root, record)
        yield record
