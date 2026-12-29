"""Conditions and phenotype rules: what ties a setting of the model to a disease, and a reading to a phenotype term.

A **condition** is a disease or state by its MONDO term, with the settings that stand for it in a model (gene function,
intake, treatment), the run that brings the model to it, and how the settings were chosen. A condition the model
cannot be set to yet is still recorded, with ``settable: false`` and what it ``needs``.

A **phenotype rule** is an HP term with the reading that shows it. The reading is one as ``readings.py`` defines them,
of the run named ``condition`` (the run of whichever condition is being looked at): an observable, alone or over the
healthy arm. ``comparison`` says which (``absolute``, in the reading's units, or ``ratio_to_healthy``), and the term is
shown when the reading is ``above`` or ``below`` the ``threshold``. ``basis`` says what the threshold rests on, and a
citation of the rule quotes it. A rule with no citation of relation ``basis`` is not used.

A phenotype record may instead say why there is no rule (``no_rule``): ``needs_threshold`` when the model writes
something that would show the term and no sourced threshold was found, or ``not_attempted`` when the term and
everything under it is left alone on purpose.

``compare`` sets the terms a condition shows against the terms its disease is annotated with in the HPO annotation
file. Nothing it finds is stored: like the result of a test, it is worked out from the records and the model as they
are, so adding a rule or changing a component never means rewriting a condition.

How an annotation's qualifiers are handled:

- only rows of aspect ``P`` (phenotypic abnormality) are terms to show; inheritance, course and modifiers are not;
- ``NOT``, or a frequency of none, makes the term one the disease is annotated as not having. Showing it is counted
  apart from a false alarm, because the annotation speaks against it;
- a frequency below ``OFTEN`` on every row makes the term one seen in a minority of patients. The model is one typical
  untreated patient, so not showing such a term is not counted as a miss; showing it is still a hit;
- onset is printed beside the term and not used: a condition is run to its settled state and has no age;
- a row limited to one sex makes the term sex-limited when every row for it is; such a term is listed apart and not
  compared, because a condition's settings do not say which sex the person is.

Every rule that could be read lands in some group, so the value of each is printed for each condition: a rule that
is not shown and answers no annotated term is ``quiet``.

A rule's term answers an annotated term when it is the same term or a more specific one (showing low serum copper
shows abnormal serum copper). A miss needs a rule for the annotated term itself.
"""

import datetime
import re

from mech_vivarium import hpo, literature, readings, records

RUN = "condition"  # the name a rule's reading uses for the run of the condition being looked at
COMPARISONS = ("absolute", "ratio_to_healthy")
DIRECTIONS = ("above", "below")
NO_RULE = ("needs_threshold", "not_attempted")
OFTEN = 0.3  # the share of patients from which the ontology calls a phenotype Frequent rather than Occasional
RUN_FIELDS = readings.RUN_FIELDS - {"name", "perturbation", "reference"}
GROUPS = ("hit", "miss", "false_alarm", "shown_though_excluded", "shown_unannotated", "absent_as_annotated",
          "not_shown_in_a_minority", "sex_limited", "needs_threshold", "not_readable", "unsourced", "nothing_to_read",
          "not_attempted", "excluded_unread", "quiet")


# --- recording ----------------------------------------------------------------------

def _term(given, prefix: str) -> dict:
    if not isinstance(given, dict) or set(given) != {"id", "label"} or not re.fullmatch(rf"{prefix}:\d{{7}}", str(given["id"])) or not given["label"]:
        raise ValueError(f"a term is {{id: {prefix}:0000000, label}}, got {given}")
    return {"id": given["id"], "label": given["label"]}


def check_condition(root, model_id: str, condition: dict) -> None:
    given = {"id", "name", "mondo", "settable", "settings", "chosen"}
    allowed = given | {"run", "xrefs", "needs", "note"}
    if set(condition) - allowed or not given <= set(condition):
        raise ValueError(f"a condition has {sorted(given)} and may have {sorted(allowed - given)}; "
                         f"missing {sorted(given - set(condition))}, unknown {sorted(set(condition) - allowed)}")
    if condition["mondo"] is None:
        if not condition.get("note"):
            raise ValueError("a condition with no MONDO term says so in its note")
    else:
        _term(condition["mondo"], "MONDO")
    if not str(condition["id"]).startswith("condition-") or not condition["name"] or not str(condition["chosen"]).strip():
        raise ValueError("a condition has an id starting 'condition-', a name, and says how its settings were chosen")
    for xref in condition.get("xrefs") or []:
        if not re.fullmatch(r"(OMIM|ORPHA|DECIPHER):\d+", str(xref)):
            raise ValueError(f"an xref names the disease as the annotation file does, as OMIM:277900 or ORPHA:905, got {xref!r}")
    if condition["settable"] is True:
        if not condition["settings"] or "run" not in condition or condition.get("needs"):
            raise ValueError("a settable condition has settings and a run, and needs nothing")
        run = condition["run"]
        if not isinstance(run, dict) or set(run) - RUN_FIELDS:
            raise ValueError(f"a condition's run is {sorted(RUN_FIELDS)}, got {run}")
        readings.check_shape([{"name": RUN, **run}], [{"name": "x", "units": "x", "run": RUN, "observable": "x"}])
        for setting in condition["settings"]:
            if set(setting) - {"component", "parameter", "value", "factor"} or ("value" in setting) == ("factor" in setting):
                raise ValueError(f"a setting is {{component, parameter}} with a value or a factor, got {setting}")
            component = records.read(root, "components", setting["component"])
            if setting["parameter"] not in {parameter["name"] for parameter in component["parameters"]}:
                raise ValueError(f"{records.ref(component)} has no parameter {setting['parameter']!r}")
    elif condition["settable"] is False:
        if condition["settings"] or "run" in condition or not condition.get("needs"):
            raise ValueError("a condition that cannot be set yet has no settings and no run, and says what it needs")
        for need in condition["needs"]:
            if not isinstance(need, dict) or not need.get("what") or set(need) - {"what", "target"}:
                raise ValueError(f"a need is {{what, target}}: what would have to be settable, and where in the model, got {need}")
            if "target" in need:
                literature.check_target(root, need["target"])
    else:
        raise ValueError(f"settable is true or false, got {condition['settable']!r}")
    records.read(root, "models", model_id)


def check_phenotype(root, phenotype: dict, terms: dict[str, dict]) -> None:
    rule = {"reading", "comparison", "direction", "threshold", "basis"}
    if not {"id", "hp"} <= set(phenotype) or set(phenotype) - {"id", "hp", "no_rule", "note"} - rule:
        raise ValueError(f"a phenotype has id and hp, and either {sorted(rule)} or no_rule; got {sorted(phenotype)}")
    term = _term(phenotype["hp"], "HP")
    if not str(phenotype["id"]).startswith("phenotype-"):
        raise ValueError("a phenotype's id starts 'phenotype-'")
    if term["id"] not in terms or terms[term["id"]]["obsolete"] or terms[term["id"]]["label"] != term["label"]:
        known = terms.get(term["id"])
        raise ValueError(f"{term['id']} is {'not a term of' if known is None else 'obsolete in' if known['obsolete'] else repr(known['label']) + ' in'} "
                         f"the recorded ontology, not {term['label']!r}")
    if "no_rule" in phenotype:
        no_rule = phenotype["no_rule"]
        if set(phenotype) & rule or not isinstance(no_rule, dict) or no_rule.get("reason") not in NO_RULE or not no_rule.get("why") \
                or set(no_rule) - {"reason", "why", "observable"}:
            raise ValueError(f"no_rule is {{reason, why}} with reason one of {NO_RULE}, and stands in place of a rule; got {no_rule}")
        return
    if not rule <= set(phenotype):
        raise ValueError(f"a rule is missing {sorted(rule - set(phenotype))}")
    reading = phenotype["reading"]
    readings.check_shape([{"name": RUN, "duration_days": 1.0, "interval_days": 1.0}], [reading])
    if "parameter" in reading or set(reading) & {"measured", "value", "predicted", "at_days"}:
        raise ValueError("a rule reads an observable of the condition's run at its end, and stores no value")
    if phenotype["comparison"] not in COMPARISONS or phenotype["direction"] not in DIRECTIONS:
        raise ValueError(f"comparison is one of {COMPARISONS} and direction one of {DIRECTIONS}")
    if isinstance(phenotype["threshold"], bool) or not isinstance(phenotype["threshold"], (int, float)) or not str(phenotype["basis"]).strip():
        raise ValueError("a rule has a number as its threshold and says what the threshold rests on")
    below = readings.parts(reading, "over")
    healthy = [part for part in (*below, *readings.parts(reading, "times")) if part.get("arm") == "healthy"]
    if reading.get("arm", "perturbed") != "perturbed":
        raise ValueError("a rule reads the perturbed arm; the healthy arm is what it may be divided by")
    if phenotype["comparison"] == "ratio_to_healthy":
        if len(below) != 1 or healthy != below or below[0]["observable"] != reading["observable"] or readings.parts(reading, "times"):
            raise ValueError("a ratio to healthy reads one observable over the same observable in the healthy arm")
    elif healthy:
        raise ValueError("an absolute rule does not read the healthy arm")


def _append_if_new(root, kind: str, body: dict) -> tuple[dict, bool]:
    """Write the record unless its latest version already says the same."""
    if records.versions(root, kind, body["id"]):
        existing = records.read(root, kind, body["id"])
        if {key: value for key, value in existing.items() if key not in ("version", "created")} == body:
            return existing, False
    return records.append(root, kind, {**body, "created": datetime.date.today().isoformat()}), True


def record(root, given: dict, author: str, read=literature.paper) -> tuple[list[dict], list[dict]]:
    """Record a file of conditions, phenotypes and the citations they rest on.

    ``given`` has ``model`` (the model the conditions belong to), ``conditions``, ``phenotypes`` and ``citations``.
    Everything is checked before anything is written. A condition, or a phenotype with a rule, has to have a citation
    of relation ``basis`` in the file or in the library already: where the setting or the threshold comes from.
    Returns the actions taken and the citations turned away. Running the same file again writes nothing.
    """
    unknown = given.keys() - {"model", "conditions", "phenotypes", "citations"}
    if unknown or "model" not in given:
        raise ValueError(f"a file has model, conditions, phenotypes and citations; unknown {sorted(unknown)}")
    model_id = given["model"]
    conditions, phenotypes, citations = (given.get(key) or [] for key in ("conditions", "phenotypes", "citations"))
    terms = hpo.ontology(root) if phenotypes else {}
    for condition in conditions:
        check_condition(root, model_id, condition)
    for phenotype in phenotypes:
        check_phenotype(root, phenotype, terms)
    for kind, entries in (("conditions", conditions), ("phenotypes", [p for p in phenotypes if "no_rule" not in p])):
        for entry in entries:
            in_file = any(c.get("target", {}).get("kind") == kind and c["target"].get("id") == entry["id"] and c.get("relation") == "basis" for c in citations)
            if not in_file and not sourced(root, kind, entry["id"]):
                raise ValueError(f"{kind}/{entry['id']} has no citation of relation 'basis': say what it rests on")
    actions = []
    for kind, entries, extra in (("conditions", conditions, {"model": model_id}), ("phenotypes", phenotypes, {})):
        for entry in entries:
            written, new = _append_if_new(root, kind, {**entry, **extra, "written_by": author})
            if new:
                actions.append({"wrote": kind[:-1], "ref": records.ref(written)})
    done, rejected = literature.ingest(root, {"model": model_id, "citations": citations}, author, read) if citations else ([], [])
    return [*actions, *done], rejected


def sourced(root, kind: str, record_id: str) -> bool:
    return any(citation["relation"] == "basis" for citation in literature.citations_of(root, kind, record_id))


# --- what a condition shows -----------------------------------------------------------

def _healthy(reading: dict) -> dict:
    """The same reading taken of the healthy arm."""
    return {**reading, "arm": "healthy", **{key: [{**part, "arm": "healthy"} for part in readings.parts(reading, key)]
                                           for key in ("over", "times") if key in reading}}


def _shows(rule: dict, value: float) -> bool:
    return value > rule["threshold"] if rule["direction"] == "above" else value < rule["threshold"]


def evaluate(root, condition: dict, phenotypes: list[dict], cache: dict | None = None) -> list[dict]:
    """Every rule read under one settable condition: its value, whether the term is shown, and whether it could be read.

    A rule is ``unsourced`` when nothing cited says where its threshold comes from, and ``not_readable`` when the
    condition's model does not write what it reads; neither is worked out. An absolute rule is also read in the
    healthy arm: a term shown in health is a fault in the rule or in the model.
    """
    if not condition["settable"]:
        raise ValueError(f"{records.ref(condition)} cannot be set yet: {[need['what'] for need in condition['needs']]}")
    writes = {output["name"] for component in readings.model_components(root, condition["model"]) for output in component["outputs"]}
    found, wanted = [], []
    for rule in phenotypes:
        if "no_rule" in rule:
            continue
        reading = rule["reading"]
        observables = {part["observable"] for part in (reading, *readings.parts(reading, "over"), *readings.parts(reading, "times"))}
        entry = {"rule": records.ref(rule), "hp": rule["hp"], "units": reading["units"], "threshold": rule["threshold"],
                 "direction": rule["direction"], "comparison": rule["comparison"]}
        if not sourced(root, "phenotypes", rule["id"]):
            found.append({**entry, "status": "unsourced"})
        elif not observables <= writes:
            found.append({**entry, "status": "not_readable", "lacks": sorted(observables - writes)})
        else:
            entry["status"] = "read"
            found.append(entry)
            wanted.append((entry, rule))
    asked = [reading for _, rule in wanted for reading in
             (rule["reading"], *([_healthy(rule["reading"])] if rule["comparison"] == "absolute" else []))]
    now = iter(readings.values(root, condition["model"], [{"name": RUN, "perturbation": condition["settings"], **condition["run"]}], asked, cache)) if asked else iter(())
    for entry, rule in wanted:
        entry["value"] = next(now)
        entry["shown"] = _shows(rule, entry["value"])
        if rule["comparison"] == "absolute":
            entry["healthy"] = next(now)
            entry["shown_in_health"] = _shows(rule, entry["healthy"])
    return found


# --- what the disease is annotated with -------------------------------------------------

def annotated(rows: list[dict], xrefs: list[str]) -> dict[str, dict]:
    """The phenotype terms a disease is annotated with under any of its ids, each with its qualifiers put together.

    Rows from several sources are merged: a term is ``excluded`` only if every row excludes it, takes the highest
    frequency any row gives (and none, meaning unqualified, if a row gives none), and is sex-limited only if every
    row is limited to the same sex.
    """
    by_term: dict[str, list[dict]] = {}
    for row in rows:
        if row["database_id"] in xrefs and row["aspect"] == "P":
            by_term.setdefault(row["hpo_id"], []).append(row)
    out = {}
    for term_id, found in by_term.items():
        shares = [hpo.frequency(row["frequency"]) for row in found]
        positive = [(row, share) for row, share in zip(found, shares) if row["qualifier"] != "NOT" and share != (0.0, 0.0)]
        unqualified = any(share is None for _, share in positive)
        top = max((share[1] for _, share in positive if share is not None), default=None)
        sexes = {row["sex"] for row, _ in positive}
        out[term_id] = {"excluded": not positive,
                        "often": bool(positive) and (unqualified or top >= OFTEN),
                        "frequency": sorted({row["frequency"] for row in found if row["frequency"]}),
                        "onset": sorted({row["onset"] for row in found if row["onset"]}),
                        "sex": sexes.pop() if len(sexes) == 1 and "" not in sexes else None,
                        "sources": sorted({row["database_id"] for row in found})}
    return out


def compare(evaluated: list[dict], phenotypes: list[dict], annotations: dict[str, dict] | None, terms: dict[str, dict]) -> dict:
    """Set what a condition shows against what its disease is annotated with. Returns the terms by group.

    ``annotations`` is None for a condition with no disease id to look up: then what it shows is listed as
    ``shown_unannotated`` and nothing is called a hit, a miss or a false alarm.
    """
    groups = {name: [] for name in GROUPS}
    read = [entry for entry in evaluated if entry["status"] == "read"]
    above = {entry["rule"]: hpo.ancestors(terms, entry["hp"]["id"]) for entry in evaluated}

    def described(term_id: str, annotation: dict | None = None, **more) -> dict:
        qualifiers = {key: annotation[key] for key in ("frequency", "onset", "sex", "sources") if annotation and annotation[key]}
        return {"hp": {"id": term_id, "label": terms[term_id]["label"]}, **qualifiers, **more}

    def reading_of(entry: dict) -> dict:
        return {key: entry[key] for key in ("rule", "value", "units", "threshold", "direction", "comparison") if key in entry}

    if annotations is None:
        for entry in read:
            groups["shown_unannotated" if entry["shown"] else "quiet"].append(described(entry["hp"]["id"], **reading_of(entry)))
        return groups
    no_rule = [phenotype for phenotype in phenotypes if "no_rule" in phenotype]
    for term_id, annotation in sorted(annotations.items()):
        answering = [entry for entry in read if term_id in above[entry["rule"]]]
        shown = [entry for entry in answering if entry["shown"]]
        exact = [entry for entry in read if entry["hp"]["id"] == term_id]
        if annotation["excluded"]:
            group = "shown_though_excluded" if shown else "absent_as_annotated" if exact else "excluded_unread"
            groups[group].append(described(term_id, annotation, **(reading_of((shown or exact)[0]) if shown or exact else {})))
        elif annotation["sex"]:
            groups["sex_limited"].append(described(term_id, annotation))
        elif shown:
            groups["hit"].append(described(term_id, annotation, **reading_of(shown[0])))
        elif exact:
            groups["miss" if annotation["often"] else "not_shown_in_a_minority"].append(described(term_id, annotation, **reading_of(exact[0])))
        else:
            other = {status: [entry for entry in evaluated if entry["status"] == status and entry["hp"]["id"] == term_id]
                     for status in ("not_readable", "unsourced")}
            wanting = [p for p in no_rule if p["no_rule"]["reason"] == "needs_threshold" and p["hp"]["id"] == term_id]
            left = [p for p in no_rule if p["no_rule"]["reason"] == "not_attempted" and p["hp"]["id"] in hpo.ancestors(terms, term_id)]
            if wanting:
                groups["needs_threshold"].append(described(term_id, annotation, why=wanting[0]["no_rule"]["why"],
                                                           **({"observable": wanting[0]["no_rule"]["observable"]} if "observable" in wanting[0]["no_rule"] else {})))
            elif other["not_readable"]:
                groups["not_readable"].append(described(term_id, annotation, rule=other["not_readable"][0]["rule"], lacks=other["not_readable"][0]["lacks"]))
            elif other["unsourced"]:
                groups["unsourced"].append(described(term_id, annotation, rule=other["unsourced"][0]["rule"]))
            elif left:
                groups["not_attempted"].append(described(term_id, annotation, under=left[0]["hp"]["label"]))
            else:
                narrower = sorted(entry["hp"]["label"] for entry in answering)
                groups["nothing_to_read"].append(described(term_id, annotation, systems=hpo.systems(terms, term_id),
                                                           **({"narrower_rules_not_shown": narrower} if narrower else {})))
    expected = [term_id for term_id, annotation in annotations.items() if not annotation["excluded"]]
    excluded = [term_id for term_id, annotation in annotations.items() if annotation["excluded"]]
    for entry in read:
        # A term on the same line as an annotated one, above or below it, is not against the annotation.
        on_a_line = any(term_id in above[entry["rule"]] or entry["hp"]["id"] in hpo.ancestors(terms, term_id) for term_id in expected)
        if entry["shown"] and not on_a_line and not any(term_id in above[entry["rule"]] for term_id in excluded):
            groups["false_alarm"].append(described(entry["hp"]["id"], **reading_of(entry)))
        elif not entry["shown"] and not any(term_id in above[entry["rule"]] for term_id in annotations):
            groups["quiet"].append(described(entry["hp"]["id"], **reading_of(entry)))
    return groups


def comparison(root, model_id: str, condition_id: str | None = None) -> list[dict]:
    """The comparison for each condition of a model, or for one. A condition that cannot be set yet is listed with what it needs."""
    conditions = [condition for condition in records.latest(root, "conditions")
                  if condition["model"] == model_id and condition_id in (None, condition["id"])]
    if not conditions:
        raise KeyError(f"no condition {condition_id or ''} of model {model_id!r} in {root}")
    phenotypes = records.latest(root, "phenotypes")
    rows, terms = hpo.annotations(root), hpo.ontology(root)
    cache, out = {}, []
    for condition in conditions:
        xrefs = condition.get("xrefs") or []
        entry = {"condition": records.ref(condition), "name": condition["name"], "mondo": condition["mondo"], "xrefs": xrefs,
                 "settable": condition["settable"], "sourced": sourced(root, "conditions", condition["id"])}
        annotations = annotated(rows, xrefs) if xrefs else None
        entry["annotated_terms"] = None if annotations is None else len(annotations)
        if not condition["settable"]:
            out.append({**entry, "needs": condition["needs"]})
            continue
        evaluated = evaluate(root, condition, phenotypes, cache)
        out.append({**entry, "groups": compare(evaluated, phenotypes, annotations, terms),
                    "shown_in_health": [e for e in evaluated if e.get("shown_in_health")]})
    return out


def faults(root) -> list[str]:
    """What is wrong with the stored conditions and phenotypes as records, without running anything."""
    found = []
    phenotypes, conditions = records.latest(root, "phenotypes"), records.latest(root, "conditions")
    terms = hpo.ontology(root) if phenotypes else {}
    ids = {row["database_id"] for row in hpo.annotations(root)} if conditions else set()
    for phenotype in phenotypes:
        term = terms.get(phenotype["hp"]["id"])
        if term is None or term["obsolete"] or term["label"] != phenotype["hp"]["label"]:
            found.append(f"{records.ref(phenotype)}: {phenotype['hp']['id']} is not {phenotype['hp']['label']!r} in the recorded ontology")
        if "no_rule" not in phenotype and not sourced(root, "phenotypes", phenotype["id"]):
            found.append(f"{records.ref(phenotype)}: no citation says what its threshold rests on")
    rules = [phenotype["hp"]["id"] for phenotype in phenotypes if "no_rule" not in phenotype]
    for term_id in sorted({term_id for term_id in rules if rules.count(term_id) > 1}):
        found.append(f"{term_id} has more than one rule")
    for condition in conditions:
        if not sourced(root, "conditions", condition["id"]):
            found.append(f"{records.ref(condition)}: no citation says what it rests on")
        for xref in condition.get("xrefs") or []:
            if xref not in ids:
                found.append(f"{records.ref(condition)}: the annotation file has no rows for {xref}")
    return found


# --- saying it ------------------------------------------------------------------------

TITLES = {"hit": "Hits", "miss": "Misses", "false_alarm": "False alarms", "shown_though_excluded": "Shown though annotated as excluded",
          "shown_unannotated": "Shown (no annotations to compare with)", "absent_as_annotated": "Absent, as annotated",
          "not_shown_in_a_minority": "Not shown, annotated in a minority of patients", "sex_limited": "Limited to one sex, not compared",
          "needs_threshold": "Readable, no sourced threshold", "not_readable": "Rule exists, this model does not write its reading",
          "unsourced": "Rule exists, without a source", "nothing_to_read": "Nothing in the model could show it",
          "not_attempted": "Not attempted", "excluded_unread": "Annotated as excluded, no rule",
          "quiet": "Not shown and not annotated"}


def _said(entry: dict) -> str:
    """One term as a phrase: its label and id, the reading beside it, and its qualifiers."""
    text = f"{entry['hp']['label']} ({entry['hp']['id']})"
    if "value" in entry:
        unit = "times healthy" if entry["comparison"] == "ratio_to_healthy" else entry["units"]
        text += f": {entry['value']:.3g} {unit}, {entry['direction']} {entry['threshold']:g} counts"
    qualifiers = [f"{key} {', '.join(entry[key]) if isinstance(entry[key], list) else entry[key]}" for key in ("frequency", "onset", "sex") if entry.get(key)]
    return text + (f" [{'; '.join(qualifiers)}]" if qualifiers else "")


def by_system(entries: list[dict]) -> dict[str, list[dict]]:
    """Terms the model has nothing for, under the organ systems they belong to; a term under two is listed under both."""
    out: dict[str, list[dict]] = {}
    for entry in entries:
        for system in entry["systems"] or ["(no system)"]:
            out.setdefault(system, []).append(entry)
    return dict(sorted(out.items()))


def as_text(found: list[dict]) -> list[str]:
    lines = []
    for entry in found:
        lines.append(f"{entry['condition']}  {entry['name']}  {(entry['mondo'] or {'id': 'no MONDO term'})['id']}  {' '.join(entry['xrefs']) or 'no disease id to look up'}"
                     f"{'' if entry['sourced'] else '  UNSOURCED'}")
        if not entry["settable"]:
            lines.append(f"  cannot be set yet; {entry['annotated_terms']} annotated terms wait on:")
            lines.extend(f"    {need['what']}" for need in entry["needs"])
            continue
        lines.append(f"  {entry['annotated_terms'] if entry['annotated_terms'] is not None else 'no'} annotated terms")
        for name in GROUPS:
            terms = entry["groups"][name]
            if not terms:
                continue
            lines.append(f"  {TITLES[name]}: {len(terms)}")
            if name == "nothing_to_read":
                lines.extend(f"    {system}: {', '.join(e['hp']['label'] for e in under)}" for system, under in by_system(terms).items())
            elif name in ("not_attempted", "excluded_unread", "sex_limited"):
                lines.append(f"    {', '.join(e['hp']['label'] for e in terms)}")
            else:
                lines.extend(f"    {_said(e)}" for e in terms)
    return lines


def as_markdown(found: list[dict]) -> list[str]:
    columns = ("hit", "miss", "false_alarm", "shown_though_excluded", "needs_threshold", "nothing_to_read", "not_attempted")
    lines = ["| Condition | Annotated terms | " + " | ".join(TITLES[name] for name in columns) + " |", "|---|---|" + "---|" * len(columns)]
    for entry in found:
        if entry["settable"]:
            counts = " | ".join(str(len(entry["groups"][name])) for name in columns)
            lines.append(f"| {entry['name']} | {entry['annotated_terms'] if entry['annotated_terms'] is not None else 'none'} | {counts} |")
        else:
            lines.append(f"| {entry['name']} | {entry['annotated_terms']} | " + " | ".join(["not settable"] + [""] * (len(columns) - 1)) + " |")
    for entry in found:
        lines += ["", f"**{entry['name']}** ({(entry['mondo'] or {'id': 'no MONDO term'})['id']}; {', '.join(entry['xrefs']) or 'no disease id in the annotation file'})", ""]
        if not entry["settable"]:
            lines.extend(f"- Cannot be set yet: {need['what']}" for need in entry["needs"])
            continue
        for name in GROUPS:
            terms = entry["groups"][name]
            if not terms:
                continue
            if name == "nothing_to_read":
                lines.append(f"- {TITLES[name]} ({len(terms)}):")
                lines.extend(f"  - {system}: {', '.join(e['hp']['label'] for e in under)}" for system, under in by_system(terms).items())
            elif name in ("not_attempted", "excluded_unread", "sex_limited"):
                lines.append(f"- {TITLES[name]} ({len(terms)}): {', '.join(e['hp']['label'] for e in terms)}")
            else:
                lines.append(f"- {TITLES[name]} ({len(terms)}): {'; '.join(_said(e) for e in terms)}")
    return lines
