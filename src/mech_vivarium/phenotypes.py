"""Conditions, phenotype rules and expectations: what ties a setting of the model to a disease, and a reading to a phenotype term.

A **condition** is a disease or state by its MONDO term, with the settings that stand for it in a model (gene function,
intake, treatment), the run that brings the model to it, and how the settings were chosen. A condition the model
cannot be set to yet is still recorded, with ``settable: false`` and what it ``needs``. ``patients`` says who has the
disease when that is not the model's adult (``infants``, ``children``).

A **phenotype rule** is an HP term with the reading that shows it. The reading is one as ``readings.py`` defines them,
of the run named ``condition`` (the run of whichever condition is being looked at): an observable, alone or over the
healthy arm. ``comparison`` says which (``absolute``, in the reading's units, or ``ratio_to_healthy``), and the term is
shown when the reading is ``above`` or ``below`` the ``threshold``. ``basis`` says what the threshold rests on, and a
citation of the rule quotes it. A rule with no citation of relation ``basis`` is not used. ``population`` says whose
reference range the threshold is, as far as the source says.

A rule may also give limits by the patient's age (``by_age``): bands of ``{from_years, to_years, threshold, population,
basis}`` that do not overlap, each resting on a quote cited on the rule. A condition run in a person of a stated age
(a setting of ``age_years``) is read against the band that holds that age, and the rule's own ``threshold`` is what is
used otherwise: for a condition with no stated age, for an age no band covers, and for the healthy arm, which is the
model's adult.

A phenotype record may instead say why there is no rule (``no_rule``): ``needs_threshold`` when the model writes
something that would show the term and no sourced threshold was found, or ``not_attempted`` when the term and
everything under it is left alone on purpose.

An **expectation** says that a finding is established for a condition on the strength of a cited source, whatever
the HPO annotation file has: the file may lack the term, list it from one patient, or list the opposite. It names
the condition and the HP term, and says in ``annotation_file`` what the file has. It needs a citation of relation
``basis`` and is not used without one. A condition with no disease id in the file gets what it is compared with
this way.

``compare`` sets what a condition shows against what is expected of it. Nothing it finds is stored: like the result
of a test, it is worked out from the records and the model as they are.

What is expected of a condition comes from two places, and each entry says which (``basis``):

- the annotation file, for the disease ids in the condition's ``xrefs``;
- the library's expectations for the condition. Where the file and an expectation speak of the same term, the
  expectation decides and what the file has is printed beside it.

How an annotation's qualifiers are read (``annotated``). Only rows of aspect ``P`` are terms to show. Each term gets
one standing from all its rows:

- ``expected``: some row gives no frequency, or a frequency term or percentage of ``OFTEN`` or more, or the counts for
  the term, pooled over the papers that give one, come to ``OFTEN`` or more among at least ``FEW_EXAMINED`` patients;
- ``reported``: the term is listed, and nothing says it is frequent: a rate below ``OFTEN``, or pooled counts among
  fewer than ``FEW_EXAMINED`` patients. One patient of one, or two of two, says the finding was seen, not how often it
  is. The model is one typical untreated patient, so not showing such a term is not a miss. ``FEW_EXAMINED`` is a
  convention with no source, so a standing that a count near it decides is marked (``near_line``) wherever it is
  printed, and a miss that rests on one is named under the summary table: record an expectation from the
  literature to put such a term on a source;
- ``not_seen``: every row is a count of none, as ``0/2``: looked for in that many patients and not found. That is an
  observation about those patients and not a statement about the disease;
- ``excluded``: every row denies the term, and one of them says so outright (``NOT``, or the frequency term Excluded).

Onset is printed and not used. A row limited to one sex makes the term sex-limited when every row for it is; a
rule decided by such a term is listed apart and not compared, because a condition's settings do not say which sex
the person is.

The output has two sets of groups, and each adds up (``adds_up``):

- every rule of the library is in exactly one of ``RULE_GROUPS`` for each condition, with its value when it was read;
- every expected term is either named under a rule (the term that decided the rule's group, or ``also`` on its line)
  or in exactly one of ``TERM_GROUPS``, which say why no rule speaks to it.

How a rule is set against the terms. A rule's term answers an expected term when it is the same term or a more
specific one (showing low serum copper shows abnormal serum copper). The term that decides a rule's group is the
expected term for the rule's own term if there is one; failing that the nearest expected term above it; failing that,
for a rule that is not shown, the nearest below it (a general finding that is absent rules out the specific one).

- shown, and the deciding term is expected or reported: ``shown_expected``;
- shown, and the deciding term is excluded or not seen: ``shown_though_excluded``, ``shown_though_not_seen``;
- shown, only a narrower term is expected: ``shown_broader``; nothing on its line: ``shown_not_annotated``. That is
  not a false alarm: the file has gaps. It becomes ``shown_expected`` when an expectation is recorded for it;
- not shown, and the rule's own term or a narrower one is expected: ``missed``. A miss is a shortfall of the model
  or of the condition's settings, whichever source the expectation came from;
- not shown, and the term is only reported: ``not_shown_reported``; only a broader term is expected:
  ``not_shown_under_broader``; the term is excluded or not seen: ``not_shown_as_excluded``, ``not_shown_not_seen``;
  nothing on its line: ``not_shown_not_annotated``.

A condition is run for the time its record gives, which is a convention and not always long enough for the model to
settle. Each reading is also taken earlier in the run, and is marked ``moving`` when it changed by more than
``readings.MOVED`` over the last fifth.
"""

import datetime
import re

from mech_vivarium import hpo, literature, mondo, readings, records

RUN = "condition"  # the name a rule's reading uses for the run of the condition being looked at
COMPARISONS = ("absolute", "ratio_to_healthy")
DIRECTIONS = ("above", "below")
NO_RULE = ("needs_threshold", "not_attempted")
PATIENTS = ("infants", "children", "adults")
POPULATIONS = (*PATIENTS, "not_stated")
OFTEN = 0.3  # the share of patients from which the ontology calls a phenotype Frequent rather than Occasional
FEW_EXAMINED = 5  # a count among fewer patients than this says the term was seen, not how often: a case report or one family
EARLIER = 0.8  # the share of a condition's run at which each reading is also taken, to see whether it is still moving
RUN_FIELDS = readings.RUN_FIELDS - {"name", "perturbation", "reference"}
AGE = "age_years"  # the setting of the person that says how old the patient a condition is run in is
STANDINGS = ("expected", "reported", "not_seen", "excluded")
RULE_GROUPS = ("shown_expected", "missed", "shown_not_annotated", "shown_though_excluded", "shown_though_not_seen", "shown_broader",
               "not_shown_reported", "not_shown_under_broader", "not_shown_as_excluded", "not_shown_not_seen", "sex_limited",
               "not_shown_not_annotated", "not_readable", "unsourced")
TERM_GROUPS = ("needs_threshold", "not_attempted", "excluded_no_rule", "nothing_to_read")
GROUPS = (*RULE_GROUPS, *TERM_GROUPS)


# --- recording ----------------------------------------------------------------------

def _term(given, prefix: str) -> dict:
    if not isinstance(given, dict) or set(given) != {"id", "label"} or not re.fullmatch(rf"{prefix}:\d{{7}}", str(given["id"])) or not given["label"]:
        raise ValueError(f"a term is {{id: {prefix}:0000000, label}}, got {given}")
    return {"id": given["id"], "label": given["label"]}


def check_condition(root, model_id: str, condition: dict) -> None:
    given = {"id", "name", "mondo", "settable", "settings", "chosen"}
    allowed = given | {"run", "xrefs", "needs", "note", "patients"}
    if set(condition) - allowed or not given <= set(condition):
        raise ValueError(f"a condition has {sorted(given)} and may have {sorted(allowed - given)}; "
                         f"missing {sorted(given - set(condition))}, unknown {sorted(set(condition) - allowed)}")
    if condition["mondo"] is None:
        if not condition.get("note"):
            raise ValueError("a condition with no MONDO term says so in its note")
    else:
        _term(condition["mondo"], "MONDO")
    if condition.get("patients", "adults") not in PATIENTS:
        raise ValueError(f"patients is one of {PATIENTS}: who has the disease, got {condition['patients']!r}")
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
    if not {"id", "hp"} <= set(phenotype) or set(phenotype) - {"id", "hp", "no_rule", "note", "population", "by_age"} - rule:
        raise ValueError(f"a phenotype has id and hp, and either {sorted(rule)} or no_rule; got {sorted(phenotype)}")
    term = _term(phenotype["hp"], "HP")
    if not str(phenotype["id"]).startswith("phenotype-"):
        raise ValueError("a phenotype's id starts 'phenotype-'")
    _current(term, terms)
    if "no_rule" in phenotype:
        no_rule = phenotype["no_rule"]
        if set(phenotype) & (rule | {"population", "by_age"}) or not isinstance(no_rule, dict) or no_rule.get("reason") not in NO_RULE or not no_rule.get("why") \
                or set(no_rule) - {"reason", "why", "observable"}:
            raise ValueError(f"no_rule is {{reason, why}} with reason one of {NO_RULE}, and stands in place of a rule; got {no_rule}")
        return
    if not rule <= set(phenotype):
        raise ValueError(f"a rule is missing {sorted(rule - set(phenotype))}")
    if phenotype.get("population", "not_stated") not in POPULATIONS:
        raise ValueError(f"population is one of {POPULATIONS}: whose reference range the threshold is, got {phenotype['population']!r}")
    reading = phenotype["reading"]
    readings.check_shape([{"name": RUN, "duration_days": 1.0, "interval_days": 1.0}], [reading])
    if "parameter" in reading or set(reading) & {"measured", "value", "predicted", "at_days"}:
        raise ValueError("a rule reads an observable of the condition's run at its end, and stores no value")
    if phenotype["comparison"] not in COMPARISONS or phenotype["direction"] not in DIRECTIONS:
        raise ValueError(f"comparison is one of {COMPARISONS} and direction one of {DIRECTIONS}")
    if isinstance(phenotype["threshold"], bool) or not isinstance(phenotype["threshold"], (int, float)) or not str(phenotype["basis"]).strip():
        raise ValueError("a rule has a number as its threshold and says what the threshold rests on")
    check_bands(phenotype)
    below = readings.parts(reading, "over")
    healthy = [part for part in (*below, *readings.parts(reading, "times")) if part.get("arm") == "healthy"]
    if reading.get("arm", "perturbed") != "perturbed":
        raise ValueError("a rule reads the perturbed arm; the healthy arm is what it may be divided by")
    if phenotype["comparison"] == "ratio_to_healthy":
        if len(below) != 1 or healthy != below or below[0]["observable"] != reading["observable"] or readings.parts(reading, "times"):
            raise ValueError("a ratio to healthy reads one observable over the same observable in the healthy arm")
    elif healthy:
        raise ValueError("an absolute rule does not read the healthy arm")


def check_bands(phenotype: dict) -> None:
    """Raise unless a rule's limits by age are well formed: bands in years that do not overlap, each with its own threshold,
    whose range it is, and what it rests on. Only a threshold in the reading's own units can differ by age."""
    bands = phenotype.get("by_age")
    if bands is None:
        return
    fields = {"from_years", "to_years", "threshold", "population", "basis"}
    if phenotype["comparison"] != "absolute" or not isinstance(bands, list) or not bands:
        raise ValueError("by_age is a list of bands on an absolute rule")
    for band in bands:
        numbers = [band.get(key) for key in ("from_years", "to_years", "threshold")] if isinstance(band, dict) else []
        if not isinstance(band, dict) or set(band) != fields or any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in numbers) \
                or not 0 <= band["from_years"] < band["to_years"] or band["population"] not in PATIENTS or not str(band["basis"]).strip():
            raise ValueError(f"a band is {sorted(fields)} with from_years below to_years, population one of {PATIENTS} and a basis, got {band}")
    ordered = sorted(bands, key=lambda band: band["from_years"])
    if ordered != bands or any(earlier["to_years"] > later["from_years"] for earlier, later in zip(ordered, ordered[1:])):
        raise ValueError("the bands of by_age are in order of age and do not overlap")


def patient_age(condition: dict) -> float | None:
    """The age in years of the person a condition is run in, if its settings state one."""
    ages = [float(setting["value"]) for setting in condition.get("settings") or [] if setting["parameter"] == AGE and setting.get("value") is not None]
    if len(ages) > 1:
        raise ValueError(f"{condition['id']} sets {AGE} more than once")
    return ages[0] if ages else None


def band_for(rule: dict, age: float | None) -> dict | None:
    """The band of a rule's limits by age that holds this age: from ``from_years`` up to, not including, ``to_years``."""
    if age is None:
        return None
    return next((band for band in rule.get("by_age") or [] if band["from_years"] <= age < band["to_years"]), None)


def check_expectation(root, expectation: dict, terms: dict[str, dict], conditions_in_file: set[str]) -> None:
    given = {"id", "condition", "hp", "annotation_file"}
    if set(expectation) - given - {"note"} or not given <= set(expectation):
        raise ValueError(f"an expectation has {sorted(given)} and may have a note; missing {sorted(given - set(expectation))}, "
                         f"unknown {sorted(set(expectation) - given - {'note'})}")
    term = _term(expectation["hp"], "HP")
    if not str(expectation["id"]).startswith("expectation-") or not str(expectation["annotation_file"]).strip():
        raise ValueError("an expectation's id starts 'expectation-', and it says what the annotation file has for the term")
    _current(term, terms)
    if expectation["condition"] not in conditions_in_file:
        records.read(root, "conditions", expectation["condition"])


def _current(term: dict, terms: dict[str, dict]) -> None:
    known = terms.get(term["id"])
    if known is None or known["obsolete"] or known["label"] != term["label"]:
        raise ValueError(f"{term['id']} is {'not a term of' if known is None else 'obsolete in' if known['obsolete'] else repr(known['label']) + ' in'} "
                         f"the recorded ontology, not {term['label']!r}")


def _append_if_new(root, kind: str, body: dict) -> tuple[dict, bool]:
    """Write the record unless its latest version already says the same."""
    if records.versions(root, kind, body["id"]):
        existing = records.read(root, kind, body["id"])
        if {key: value for key, value in existing.items() if key not in ("version", "created")} == body:
            return existing, False
    return records.append(root, kind, {**body, "created": datetime.date.today().isoformat()}), True


def record(root, given: dict, author: str, read=literature.paper) -> tuple[list[dict], list[dict]]:
    """Record a file of conditions, phenotypes, expectations and the citations they rest on.

    ``given`` has ``model`` (the model the conditions belong to), ``conditions``, ``phenotypes``, ``expectations`` and
    ``citations``. Everything is checked before anything is written, the citations included: each quote is looked for
    in its paper first, and if any citation would be turned away nothing is written and the citations turned away
    are returned. A condition, a phenotype with a rule, or an expectation has to have a citation of relation ``basis``
    in the file or in the library already: where the setting, the threshold or the finding comes from.
    Returns the actions taken and the citations turned away. Running the same file again writes nothing.
    """
    unknown = given.keys() - {"model", "conditions", "phenotypes", "expectations", "citations"}
    if unknown or "model" not in given:
        raise ValueError(f"a file has model, conditions, phenotypes, expectations and citations; unknown {sorted(unknown)}")
    model_id = given["model"]
    conditions, phenotypes, expectations, citations = (given.get(key) or [] for key in ("conditions", "phenotypes", "expectations", "citations"))
    terms = hpo.ontology(root) if phenotypes or expectations else {}
    for condition in conditions:
        check_condition(root, model_id, condition)
    for phenotype in phenotypes:
        check_phenotype(root, phenotype, terms)
    for expectation in expectations:
        check_expectation(root, expectation, terms, {condition["id"] for condition in conditions})
    entries = (("conditions", conditions, {"model": model_id}), ("phenotypes", phenotypes, {}), ("expectations", expectations, {}))
    for kind, given_entries, _ in entries:
        for entry in given_entries:
            if kind == "phenotypes" and "no_rule" in entry:
                continue
            in_file = any(c.get("target", {}).get("kind") == kind and c["target"].get("id") == entry["id"] and c.get("relation") == "basis" for c in citations)
            if not in_file and not sourced(root, kind, entry["id"]):
                raise ValueError(f"{kind}/{entry['id']} has no citation of relation 'basis': say what it rests on")
    # The citations are checked against their papers before anything is written, so that one turned away leaves
    # no condition or rule behind without its basis. A target written by this file does not exist yet.
    pending = {(kind, entry["id"]) for kind, given_entries, _ in entries for entry in given_entries}
    rejected = []
    for index, finding in enumerate(citations):
        try:
            if finding.get("relation") == "differs":
                raise ValueError("a citation that reports a difference goes in a findings file with its difference (mech cite), not here")
            literature.checked(root, finding, read, pending)
            if finding.get("readings"):
                readings.check_shape(finding.get("runs") or [], finding["readings"])
        except (ValueError, LookupError, KeyError) as problem:
            rejected.append({"citation": finding.get("key") or index, "pmid": finding.get("pmid"), "why": str(problem)})
    if rejected:
        return [], rejected
    actions = []
    for kind, given_entries, extra in entries:
        for entry in given_entries:
            written, new = _append_if_new(root, kind, {**entry, **extra, "written_by": author})
            if new:
                actions.append({"wrote": kind[:-1], "ref": records.ref(written)})
    done, rejected = literature.ingest(root, {"model": model_id, "citations": citations}, author, read) if citations else ([], [])
    if rejected:
        raise RuntimeError(f"citations that passed their checks were turned away when written, after {len(actions)} records went in: {rejected}")
    return [*actions, *done], []


def sourced(root, kind: str, record_id: str) -> bool:
    return any(citation["relation"] == "basis" for citation in literature.citations_of(root, kind, record_id))


# --- what a condition shows -----------------------------------------------------------

def _healthy(reading: dict) -> dict:
    """The same reading taken of the healthy arm."""
    return {**reading, "arm": "healthy", **{key: [{**part, "arm": "healthy"} for part in readings.parts(reading, key)]
                                           for key in ("over", "times") if key in reading}}


def _of_run(reading: dict, run: str) -> dict:
    """The same reading taken of another run."""
    return {**reading, "run": run, **{key: [{**part, "run": run} for part in readings.parts(reading, key)]
                                      for key in ("over", "times") if key in reading}}


def _shows(rule: dict, value: float, threshold: float | None = None) -> bool:
    """Whether a value is past the rule's threshold, or past another given in its place (a limit for the patient's age)."""
    threshold = rule["threshold"] if threshold is None else threshold
    return value > threshold if rule["direction"] == "above" else value < threshold


def evaluate(root, condition: dict, phenotypes: list[dict], cache: dict | None = None) -> list[dict]:
    """Every rule under one settable condition: its value, whether the term is shown, and whether it could be read.

    A rule is ``unsourced`` when nothing cited says where its threshold comes from, and ``not_readable`` when the
    condition's model does not write what it reads; neither is worked out. An absolute rule is also read in the
    healthy arm: a term shown in health is a fault in the rule or in the model. A run given as a duration is made a
    second time to ``EARLIER`` of its length, and a reading that differs between the two by more than
    ``readings.MOVED`` is ``moving``: the run did not bring it to rest. Where the condition states its patient's age and
    the rule has a limit for that age, that limit is the threshold and ``band`` says which it is; the healthy arm, the
    model's adult, is still read against the rule's own threshold. Otherwise ``limit`` is set where the rule's
    reference range is not that of the condition's patients.
    """
    if not condition["settable"]:
        raise ValueError(f"{records.ref(condition)} cannot be set yet: {[need['what'] for need in condition['needs']]}")
    writes = {output["name"] for component in readings.model_components(root, condition["model"]) for output in component["outputs"]}
    runs, earlier = [{"name": RUN, "perturbation": condition["settings"], **condition["run"]}], None
    if "duration_days" in condition["run"]:
        days, interval = float(condition["run"]["duration_days"]), float(condition["run"]["interval_days"])
        steps = int(EARLIER * days / interval + 1e-9)
        if 0 < steps * interval < days:
            # The same run stopped earlier, at the end of one of its own intervals.
            earlier = steps * interval
            runs.append({**runs[0], "name": "earlier", "duration_days": earlier})
    patients, age = condition.get("patients", "adults"), patient_age(condition)
    found, wanted = [], []
    for rule in phenotypes:
        if "no_rule" in rule:
            continue
        reading = rule["reading"]
        observables = {part["observable"] for part in (reading, *readings.parts(reading, "over"), *readings.parts(reading, "times"))}
        entry = {"rule": records.ref(rule), "hp": rule["hp"], "units": reading["units"], "threshold": rule["threshold"],
                 "direction": rule["direction"], "comparison": rule["comparison"]}
        band = band_for(rule, age)
        if band:
            entry["threshold"] = band["threshold"]
            entry["band"] = {key: band[key] for key in ("from_years", "to_years", "population")}
        elif patients != "adults" and rule["comparison"] == "absolute" and rule.get("population", "not_stated") != patients:
            entry["limit"] = {"range_of": rule.get("population", "not_stated"), "patients": patients}
        if not sourced(root, "phenotypes", rule["id"]):
            found.append({**entry, "status": "unsourced"})
        elif not observables <= writes:
            found.append({**entry, "status": "not_readable", "lacks": sorted(observables - writes)})
        else:
            entry["status"] = "read"
            found.append(entry)
            wanted.append((entry, rule))
    asked = [reading for _, rule in wanted for reading in
             (rule["reading"], *([_of_run(rule["reading"], "earlier")] if earlier else []),
              *([_healthy(rule["reading"])] if rule["comparison"] == "absolute" else []))]
    now = iter(readings.values(root, condition["model"], runs, asked, cache)) if asked else iter(())
    for entry, rule in wanted:
        entry["value"] = next(now)
        entry["shown"] = _shows(rule, entry["value"], entry["threshold"])
        if earlier:
            entry["earlier"], entry["earlier_days"] = next(now), earlier
            entry["moving"] = readings.has_moved(entry["earlier"], entry["value"])
        if rule["comparison"] == "absolute":
            entry["healthy"] = next(now)
            entry["shown_in_health"] = _shows(rule, entry["healthy"])
    return found


# --- what is expected of the condition ---------------------------------------------------

def annotated(rows: list[dict], xrefs: list[str]) -> dict[str, dict]:
    """The phenotype terms a disease is annotated with under any of its ids, each with its rows put together.

    Counts are pooled before the rule on few patients is applied: the patients with the term and the patients
    examined are summed over the papers that give a count for it (``pooled``). A paper is counted once for a term: the
    same report is often listed under both the OMIM and the Orphanet id, and of several counts from one reference
    the one among the most patients is taken. Rows with no reference each stand alone.

    The term is ``expected`` when a row gives no frequency, or a frequency term or percentage of ``OFTEN`` or more, or
    the pooled count is at least ``OFTEN`` among at least ``FEW_EXAMINED``; ``reported`` when it is listed otherwise;
    ``excluded`` or ``not_seen`` only when no row is positive. ``by_count`` says the standing is what the pooled
    count makes it and no other row would give it, and ``near_line`` that the count is close enough to
    ``FEW_EXAMINED`` (from two below it to under twice it) for the convention to be what decides. ``examined`` is
    how many patients the pooled count was taken among. A term is sex-limited only if every positive row is
    limited to the same sex.
    """
    by_term: dict[str, list[dict]] = {}
    for row in rows:
        if row["database_id"] in xrefs and row["aspect"] == "P":
            by_term.setdefault(row["hpo_id"], []).append(row)
    out = {}
    for term_id, found in by_term.items():
        denied, said, counts, positive = False, set(), {}, []
        for index, row in enumerate(found):
            share, among = hpo.frequency(row["frequency"]), hpo.examined(row["frequency"])
            if row["qualifier"] == "NOT" or (share == (0.0, 0.0) and among is None):
                denied = True
            elif among is not None:
                seen = round(share[0] * among)
                paper = row["reference"] or f"row {index}"
                if paper not in counts or among > counts[paper][1]:
                    counts[paper] = (seen, among)
                if seen:
                    positive.append(row)
            else:
                said.add("expected" if share is None or share[1] >= OFTEN else "reported")
                positive.append(row)
        seen, among = sum(count[0] for count in counts.values()), sum(count[1] for count in counts.values())
        counted = None if not seen else "expected" if among >= FEW_EXAMINED and seen / among >= OFTEN else "reported"
        without = next((name for name in ("expected", "reported") if name in said), None)
        standing = next((name for name in ("expected", "reported") if name in (*said, counted)), None) \
            or ("excluded" if denied else "not_seen")
        sexes = {row["sex"] for row in positive}
        by_count = standing in ("expected", "reported") and standing != without
        out[term_id] = {"standing": standing, "basis": "file", "examined": among,
                        **({"pooled": {"seen": seen, "examined": among, "papers": len(counts)}} if counts else {}),
                        "by_count": by_count,
                        "near_line": by_count and seen / among >= OFTEN and FEW_EXAMINED - 2 <= among < 2 * FEW_EXAMINED,
                        "frequency": sorted({row["frequency"] for row in found if row["frequency"]}),
                        "onset": sorted({row["onset"] for row in found if row["onset"]}),
                        "sex": sexes.pop() if len(sexes) == 1 and "" not in sexes else None,
                        "sources": sorted({row["database_id"] for row in found})}
    return out


def expectations_of(root, condition_id: str) -> list[dict]:
    """The library's sourced expectations for one condition."""
    return [expectation for expectation in records.latest(root, "expectations")
            if expectation["condition"] == condition_id and sourced(root, "expectations", expectation["id"])]


def expected(annotations: dict[str, dict] | None, expectations: list[dict]) -> dict[str, dict]:
    """What is expected of a condition, by term: the annotation file's terms with the library's expectations laid over them.

    An expectation makes its term ``expected`` on the strength of the literature. What the file has for the term, if
    anything, is kept beside it (``file``), with the expectation's own account of the file (``file_has``).
    """
    merged = {term_id: dict(annotation) for term_id, annotation in (annotations or {}).items()}
    for expectation in expectations:
        in_file = merged.get(expectation["hp"]["id"])
        agrees = in_file is not None and in_file["standing"] == "expected"
        merged[expectation["hp"]["id"]] = {
            **(in_file or {"examined": 0, "frequency": [], "onset": [], "sex": None, "sources": []}),
            "by_count": False, "near_line": False,  # the expectation rests on its source, whatever the file's counts are
            "standing": "expected", "basis": "file and literature" if agrees else "literature",
            "expectation": records.ref(expectation), "file_has": expectation["annotation_file"],
            **({"file": in_file["standing"]} if in_file is not None else {})}
    return merged


def compare(evaluated: list[dict], phenotypes: list[dict], annotations: dict[str, dict] | None, terms: dict[str, dict],
            expectations: list[dict] | tuple = ()) -> dict:
    """Set what a condition shows against what is expected of it. Returns the rules and the terms by group.

    ``annotations`` is None for a condition with no disease id to look up: then only the library's expectations
    stand, and a rule they do not speak of is ``shown_not_annotated`` or ``not_shown_not_annotated``.
    """
    groups = {name: [] for name in GROUPS}
    merged = expected(annotations, list(expectations))
    above = {term_id: hpo.ancestors(terms, term_id) for term_id in {*merged, *(entry["hp"]["id"] for entry in evaluated)}}

    def described(term_id: str, **more) -> dict:
        about = merged.get(term_id) or {}
        qualifiers = {key: about[key] for key in ("standing", "basis", "frequency", "pooled", "by_count", "near_line", "onset", "sex", "sources", "expectation", "file_has", "file") if about.get(key)}
        return {"hp": {"id": term_id, "label": terms[term_id]["label"]}, **qualifiers, **more}

    def nearest(candidates: list[str], below: bool, first: tuple) -> str | None:
        """Of the expected terms above (or below) a rule's term, one with no other between it and the rule."""
        near = [t for t in candidates if not any(other != t and (t in above[other] if not below else other in above[t]) for other in candidates)]
        return min(near, key=lambda t: (first.index(merged[t]["standing"]), t), default=None)

    answered: set[str] = set()
    for entry in evaluated:
        own = entry["hp"]["id"]
        ups = sorted(t for t in above[own] if t != own and t in merged)
        downs = sorted(t for t in merged if t != own and own in above[t])
        reading = {key: entry[key] for key in ("rule", "value", "units", "threshold", "direction", "comparison", "earlier", "earlier_days", "moving", "limit", "band", "lacks") if key in entry}
        if entry["status"] != "read":
            group, against, line = entry["status"], own if own in merged else None, []
        elif entry["shown"]:
            against = own if own in merged else nearest(ups, False, ("excluded", "not_seen", "expected", "reported"))
            line = ups
            if against is None:
                against = nearest([t for t in downs if merged[t]["standing"] in ("expected", "reported")], True, STANDINGS)
                group, line = ("shown_broader", downs) if against else ("shown_not_annotated", [])
            else:
                group = {"expected": "shown_expected", "reported": "shown_expected", "excluded": "shown_though_excluded",
                         "not_seen": "shown_though_not_seen"}[merged[against]["standing"]]
        else:
            line = [*ups, *downs]
            positive_below = [t for t in downs if merged[t]["standing"] in ("expected", "reported")]
            if own in merged:
                against = own
                group = {"expected": "missed", "reported": "not_shown_reported", "excluded": "not_shown_as_excluded", "not_seen": "not_shown_not_seen"}[merged[own]["standing"]]
            elif positive_below:
                against = nearest(positive_below, True, STANDINGS)
                group = "missed" if merged[against]["standing"] == "expected" else "not_shown_reported"
            elif ups or downs:
                against = nearest(ups, False, STANDINGS) if ups else nearest(downs, True, STANDINGS)
                group = {"expected": "not_shown_under_broader", "reported": "not_shown_under_broader", "excluded": "not_shown_as_excluded",
                         "not_seen": "not_shown_not_seen"}[merged[against]["standing"]]
            else:
                group, against = "not_shown_not_annotated", None
        if against and merged[against]["sex"] and group in ("shown_expected", "missed", "not_shown_reported", "shown_broader", "not_shown_under_broader"):
            group = "sex_limited"
        on_line = [t for t in ([own] if own in merged else []) + line if t != against]
        answered.update([against] if against else [], on_line)
        groups[group].append({"hp": entry["hp"], **reading, **({"against": described(against)} if against else {}),
                              **({"also": [described(t) for t in on_line]} if on_line else {})})
    no_rule = [phenotype for phenotype in phenotypes if "no_rule" in phenotype]
    for term_id in sorted(set(merged) - answered):
        wanting = [p for p in no_rule if p["no_rule"]["reason"] == "needs_threshold" and p["hp"]["id"] == term_id]
        left = [p for p in no_rule if p["no_rule"]["reason"] == "not_attempted" and p["hp"]["id"] in above[term_id]]
        if merged[term_id]["standing"] in ("excluded", "not_seen"):
            groups["excluded_no_rule"].append(described(term_id))
        elif wanting:
            groups["needs_threshold"].append(described(term_id, why=wanting[0]["no_rule"]["why"],
                                                       **({"observable": wanting[0]["no_rule"]["observable"]} if "observable" in wanting[0]["no_rule"] else {})))
        elif left:
            groups["not_attempted"].append(described(term_id, under=left[0]["hp"]["label"]))
        else:
            groups["nothing_to_read"].append(described(term_id, systems=hpo.systems(terms, term_id)))
    return groups


def answered(groups: dict) -> list[str]:
    """The expected terms a rule speaks to: the one that decided each rule's group and those also on its line."""
    return sorted({term["hp"]["id"] for name in RULE_GROUPS for entry in groups[name] for term in ([entry["against"]] if "against" in entry else []) + entry.get("also", [])})


def adds_up(entry: dict) -> list[str]:
    """What does not add up in one condition's comparison; empty when every rule and every expected term is in one place."""
    if not entry["settable"]:
        return []
    groups, found = entry["groups"], []
    rules = [e["rule"] for name in RULE_GROUPS for e in groups[name]]
    if len(rules) != entry["rules"] or len(set(rules)) != len(rules):
        found.append(f"{entry['condition']}: {entry['rules']} rules, and the rule groups hold {len(rules)} entries for {len(set(rules))} rules")
    by_rule, listed = answered(groups), [e["hp"]["id"] for name in TERM_GROUPS for e in groups[name]]
    if len(set(listed)) != len(listed) or set(by_rule) & set(listed) or len(by_rule) + len(listed) != entry["expected_terms"]:
        found.append(f"{entry['condition']}: {entry['expected_terms']} expected terms, {len(by_rule)} under a rule and {len(listed)} in the term groups "
                     f"({len(set(by_rule) & set(listed))} in both)")
    return found


def comparison(root, model_id: str, condition_id: str | None = None) -> list[dict]:
    """The comparison for each condition of a model, or for one. A condition that cannot be set yet is listed with what it needs."""
    conditions = [condition for condition in records.latest(root, "conditions")
                  if condition["model"] == model_id and condition_id in (None, condition["id"])]
    if not conditions:
        raise KeyError(f"no condition {condition_id or ''} of model {model_id!r} in {root}")
    phenotypes = records.latest(root, "phenotypes")
    rows, terms = hpo.annotations(root), hpo.ontology(root)
    differences = [d for d in records.latest(root, "differences") if d["standing"] == "open" and d["target"]["kind"] == "conditions"]
    cache, out = {}, []
    for condition in conditions:
        xrefs = condition.get("xrefs") or []
        annotations = annotated(rows, xrefs) if xrefs else None
        expectations = expectations_of(root, condition["id"])
        entry = {"condition": records.ref(condition), "name": condition["name"], "mondo": condition["mondo"], "xrefs": xrefs,
                 "settable": condition["settable"], "sourced": sourced(root, "conditions", condition["id"]),
                 "patients": condition.get("patients", "adults"), "age_years": patient_age(condition) if condition["settable"] else None,
                 "annotated_terms": None if annotations is None else len(annotations),
                 "literature_terms": len(expectations), "expected_terms": len(expected(annotations, expectations)),
                 "differences": [{"ref": records.ref(d), "model": d["model"], "literature": d["literature"]} for d in differences if d["target"]["id"] == condition["id"]]}
        if not condition["settable"]:
            out.append({**entry, "needs": condition["needs"]})
            continue
        evaluated = evaluate(root, condition, phenotypes, cache)
        out.append({**entry, "rules": len(evaluated), "groups": compare(evaluated, phenotypes, annotations, terms, expectations),
                    "shown_in_health": [e for e in evaluated if e.get("shown_in_health")]})
    return out


def faults(root) -> list[str]:
    """What is wrong with the stored conditions, phenotypes and expectations as records, without running anything."""
    found = []
    phenotypes, conditions, expectations = (records.latest(root, kind) for kind in ("phenotypes", "conditions", "expectations"))
    terms = hpo.ontology(root) if phenotypes or expectations else {}
    ids = {row["database_id"] for row in hpo.annotations(root)} if conditions else set()
    units: dict[str, set[str]] = {}
    for component in records.latest(root, "components") if phenotypes else []:
        for output in component["outputs"]:
            units.setdefault(output["name"], set()).add(output["units"])
    for record in (*phenotypes, *expectations):
        term = terms.get(record["hp"]["id"])
        if term is None or term["obsolete"] or term["label"] != record["hp"]["label"]:
            found.append(f"{records.ref(record)}: {record['hp']['id']} is not {record['hp']['label']!r} in the recorded ontology")
    for phenotype in phenotypes:
        if "no_rule" in phenotype:
            observable = phenotype["no_rule"].get("observable")
            if observable and observable not in units:
                found.append(f"{records.ref(phenotype)}: no component writes {observable!r}")
            continue
        if not sourced(root, "phenotypes", phenotype["id"]):
            found.append(f"{records.ref(phenotype)}: no citation says what its threshold rests on")
        reading = phenotype["reading"]
        for part in (reading, *readings.parts(reading, "over"), *readings.parts(reading, "times")):
            if part["observable"] not in units:
                found.append(f"{records.ref(phenotype)}: no component writes {part['observable']!r}")
        # Only a reading taken as it is written can be held to the output's units: a scale or a ratio changes them.
        plain = phenotype["comparison"] == "absolute" and not set(reading) & {"scale", "over", "times"}
        if plain and reading["observable"] in units and reading["units"] not in units[reading["observable"]]:
            found.append(f"{records.ref(phenotype)}: reads {reading['observable']} in {reading['units']}, and it is written in {sorted(units[reading['observable']])}")
    rules = [phenotype["hp"]["id"] for phenotype in phenotypes if "no_rule" not in phenotype]
    for term_id in sorted({term_id for term_id in rules if rules.count(term_id) > 1}):
        found.append(f"{term_id} has more than one rule")
    for condition in conditions:
        if not sourced(root, "conditions", condition["id"]):
            found.append(f"{records.ref(condition)}: no citation says what it rests on")
        for xref in condition.get("xrefs") or []:
            if xref not in ids:
                found.append(f"{records.ref(condition)}: the annotation file has no rows for {xref}")
    found.extend(mondo.faults(root, conditions))
    about = [(expectation["condition"], expectation["hp"]["id"]) for expectation in expectations]
    for expectation in expectations:
        if expectation["condition"] not in {condition["id"] for condition in conditions}:
            found.append(f"{records.ref(expectation)}: no condition {expectation['condition']!r}")
        if not sourced(root, "expectations", expectation["id"]):
            found.append(f"{records.ref(expectation)}: no citation says the finding is established")
        if about.count((expectation["condition"], expectation["hp"]["id"])) > 1:
            found.append(f"{records.ref(expectation)}: {expectation['condition']} has more than one expectation for {expectation['hp']['id']}")
    return found


# --- saying it ------------------------------------------------------------------------

TITLES = {"shown_expected": "Shown, as expected", "missed": "Not shown, though expected: a miss",
          "shown_not_annotated": "Shown, not annotated", "shown_though_excluded": "Shown, though annotated as excluded",
          "shown_though_not_seen": "Shown, though not seen in the patients examined",
          "shown_broader": "Shown, and only a narrower term is expected",
          "not_shown_reported": "Not shown; reported in a minority or in too few patients for a rate",
          "not_shown_under_broader": "Not shown; only a broader term is expected",
          "not_shown_as_excluded": "Not shown, as annotated (excluded)", "not_shown_not_seen": "Not shown, and not seen in the patients examined",
          "sex_limited": "Limited to one sex, not compared", "not_shown_not_annotated": "Not shown and not annotated",
          "not_readable": "Rule not read: this model does not write its reading", "unsourced": "Rule not read: it has no source",
          "needs_threshold": "The model writes what would show it; no sourced threshold", "not_attempted": "Not attempted",
          "excluded_no_rule": "Annotated as excluded or not seen, no rule", "nothing_to_read": "No rule reads it"}
SHORT = {"shown_expected": "Shown, expected", "missed": "Missed", "shown_not_annotated": "Shown, not annotated",
         "shown_though_excluded": "Shown, excluded", "shown_though_not_seen": "Shown, not seen in patients", "shown_broader": "Shown, narrower expected",
         "not_shown_reported": "Not shown, only reported", "not_shown_under_broader": "Not shown, broader expected",
         "not_shown_as_excluded": "Not shown, excluded", "not_shown_not_seen": "Not shown, not seen in patients", "sex_limited": "One sex",
         "not_shown_not_annotated": "Not shown, not annotated", "not_readable": "Not readable", "unsourced": "No source",
         "needs_threshold": "No threshold", "not_attempted": "Not attempted", "excluded_no_rule": "Excluded or not seen", "nothing_to_read": "No rule"}


def _qualified(term: dict) -> str:
    """What is known of an expected term, in brackets: where the expectation comes from and how strong it is."""
    said = []
    if term.get("basis", "file") != "file":
        said.append(f"from the literature ({term['expectation']}){' and the file' if term['basis'] == 'file and literature' else ''}; the file has: {term['file_has']}")
    else:
        if term.get("standing") in ("reported", "not_seen"):
            said.append({"reported": "reported", "not_seen": "not seen"}[term["standing"]])
        if term.get("by_count"):
            pooled = term["pooled"]
            said.append(f"{pooled['seen']} of {pooled['examined']} patients in {pooled['papers']} paper{'s' if pooled['papers'] > 1 else ''}"
                        + (f": near the line of {FEW_EXAMINED} examined, so this standing rests on that convention" if term.get("near_line") else ""))
    said += [f"{key} {', '.join(term[key]) if isinstance(term[key], list) else term[key]}" for key in ("frequency", "onset", "sex") if term.get(key)]
    return f" [{'; '.join(said)}]" if said else ""


def _said(entry: dict) -> str:
    """One rule or term as a phrase: its label and id, the reading beside it, and what it is set against."""
    text = f"{entry['hp']['label']} ({entry['hp']['id']})"
    if "value" in entry:
        unit = "times healthy" if entry["comparison"] == "ratio_to_healthy" else entry["units"]
        text += f": {entry['value']:.3g} {unit}, {entry['direction']} {entry['threshold']:g} counts"
        if entry.get("moving"):
            text += f", still moving ({entry['earlier']:.3g} at day {entry['earlier_days']:g})"
        if entry.get("band"):
            text += f", the limit for {entry['band']['population']} of {entry['band']['from_years']:g} to {entry['band']['to_years']:g} years"
        if entry.get("limit"):
            whose = "a reference range whose population is not stated" if entry["limit"]["range_of"] == "not_stated" else f"a reference range of {entry['limit']['range_of']}"
            text += f", {whose}, used for {entry['limit']['patients']}"
    elif "lacks" in entry:
        text += f": needs {', '.join(entry['lacks'])}"
    if "against" in entry:
        against = entry["against"]
        text += ("" if against["hp"]["id"] == entry["hp"]["id"] else f", against {against['hp']['label']} ({against['hp']['id']})") + _qualified(against)
    else:
        text += _qualified(entry)
    if entry.get("also"):
        text += f"; also on its line: {', '.join(term['hp']['label'] for term in entry['also'])}"
    return text


def by_system(entries: list[dict]) -> dict[str, list[dict]]:
    """Terms no rule reads, under the organ systems they belong to; a term under two is listed under both."""
    out: dict[str, list[dict]] = {}
    for entry in entries:
        for system in entry["systems"] or ["(no system)"]:
            out.setdefault(system, []).append(entry)
    return dict(sorted(out.items()))


def _header(entry: dict) -> list[str]:
    """What is expected of a condition and from where, and what is already known to differ."""
    file = "no disease id to look up in the annotation file" if entry["annotated_terms"] is None else f"{entry['annotated_terms']} terms in the annotation file"
    both = (entry["annotated_terms"] or 0) + entry["literature_terms"] - entry["expected_terms"]
    lines = [f"{entry['expected_terms']} expected terms: {file}, {entry['literature_terms']} from the literature{f' ({both} of them in both)' if both else ''}"]
    if entry["patients"] != "adults":
        lines.append(f"The patients are {entry['patients']}; the condition is run in a person of {entry['age_years']:g} years." if entry.get("age_years") is not None
                     else f"The patients are {entry['patients']}; the model is an adult.")
    lines.extend(f"Known difference ({d['ref']}): the model: {d['model']} The literature: {d['literature']}" for d in entry["differences"])
    return lines


def as_text(found: list[dict]) -> list[str]:
    lines = []
    for entry in found:
        lines.append(f"{entry['condition']}  {entry['name']}  {(entry['mondo'] or {'id': 'no MONDO term'})['id']}  {' '.join(entry['xrefs']) or 'no disease id to look up'}"
                     f"{'' if entry['sourced'] else '  UNSOURCED'}")
        lines.extend(f"  {line}" for line in _header(entry))
        if not entry["settable"]:
            lines.append("  cannot be set yet; the expected terms wait on:")
            lines.extend(f"    {need['what']}" for need in entry["needs"])
            continue
        groups = entry["groups"]
        lines.append(f"  {entry['rules']} rules:")
        for name in RULE_GROUPS:
            if groups[name]:
                lines.append(f"    {TITLES[name]}: {len(groups[name])}")
                lines.extend(f"      {_said(e)}" for e in groups[name])
        rest = any(groups[name] for name in TERM_GROUPS)
        lines.append(f"  of the {entry['expected_terms']} expected terms, {len(answered(groups))} are under the rules above{'; the rest:' if rest else ' and none is left'}")
        for name in TERM_GROUPS:
            terms = groups[name]
            if not terms:
                continue
            lines.append(f"    {TITLES[name]}: {len(terms)}")
            if name == "nothing_to_read":
                lines.extend(f"      {system}: {', '.join(e['hp']['label'] for e in under)}" for system, under in by_system(terms).items())
            elif name == "needs_threshold":
                lines.extend(f"      {_said(e)}" for e in terms)
            else:
                lines.append(f"      {', '.join(e['hp']['label'] for e in terms)}")
    return lines


def summary(found: list[dict]) -> dict:
    """The counts of a comparison as data: what ``as_markdown`` prints as its two tables and the line under the first.

    ``rule_columns`` are the rule groups any condition has an entry in, with the first three always. ``rules`` has one
    row per condition with how many rules are in each of those groups; ``terms`` one row per condition with how many
    expected terms it has, from where, how many are under a rule and how many in each of ``TERM_GROUPS``. A condition
    that cannot be set has no counts. ``near_line_misses`` are the misses that rest on a count near ``FEW_EXAMINED``.
    """
    run = [entry for entry in found if entry["settable"]]
    columns = [name for name in RULE_GROUPS if name in ("shown_expected", "missed", "shown_not_annotated") or any(entry["groups"][name] for entry in run)]
    rules, terms = [], []
    for entry in found:
        row = {"condition": entry["condition"], "name": entry["name"], "settable": entry["settable"]}
        rules.append({**row, **({"rules": entry["rules"], "counts": {name: len(entry["groups"][name]) for name in columns}} if entry["settable"] else {})})
        terms.append({**row, "expected_terms": entry["expected_terms"], "annotated_terms": entry["annotated_terms"], "literature_terms": entry["literature_terms"],
                      "both": (entry["annotated_terms"] or 0) + entry["literature_terms"] - entry["expected_terms"],
                      **({"under_rule": len(answered(entry["groups"])), "counts": {name: len(entry["groups"][name]) for name in TERM_GROUPS}} if entry["settable"] else {})})
    resting = [{"condition": entry["condition"], "name": entry["name"], "hp": e["hp"], "seen": e["against"]["pooled"]["seen"], "examined": e["against"]["pooled"]["examined"]}
               for entry in run for e in entry["groups"]["missed"] if e["against"].get("near_line")]
    return {"rule_columns": columns, "term_columns": list(TERM_GROUPS), "rules": rules, "terms": terms, "near_line_misses": resting}


def as_markdown(found: list[dict]) -> list[str]:
    counted = summary(found)
    columns = counted["rule_columns"]
    lines = ["Each rule of the library, once per condition:", "",
             "| Condition | Rules | " + " | ".join(SHORT[name] for name in columns) + " |", "|---|---|" + "---|" * len(columns)]
    for row in counted["rules"]:
        if row["settable"]:
            lines.append(f"| {row['name']} | {row['rules']} | " + " | ".join(str(row["counts"][name]) for name in columns) + " |")
        else:
            lines.append(f"| {row['name']} | not settable |" + " |" * len(columns))
    resting = [f"{miss['name']}: {miss['hp']['label']} ({miss['seen']} of {miss['examined']})" for miss in counted["near_line_misses"]]
    if resting:
        lines += ["", f"Misses that rest on a count near the line of {FEW_EXAMINED} patients examined, and on nothing else: " + "; ".join(resting) + "."]
    lines += ["", "Each expected term, once per condition:", "",
              "| Condition | Expected terms | In the file | From the literature | In both | Under a rule | " + " | ".join(SHORT[name] for name in TERM_GROUPS) + " |",
              "|---|---|---|---|---|---|" + "---|" * len(TERM_GROUPS)]
    for row in counted["terms"]:
        start = f"| {row['name']} | {row['expected_terms']} | {row['annotated_terms'] if row['annotated_terms'] is not None else 'none'} | {row['literature_terms']} | "
        start += f"{row['both']} | "
        if row["settable"]:
            lines.append(start + f"{row['under_rule']} | " + " | ".join(str(row["counts"][name]) for name in TERM_GROUPS) + " |")
        else:
            lines.append(start + "not settable |" + " |" * len(TERM_GROUPS))
    for entry in found:
        lines += ["", f"**{entry['name']}** ({(entry['mondo'] or {'id': 'no MONDO term'})['id']}; {', '.join(entry['xrefs']) or 'no disease id in the annotation file'})", ""]
        lines.extend(f"- {line}" for line in _header(entry))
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
            elif name in ("not_attempted", "excluded_no_rule"):
                lines.append(f"- {TITLES[name]} ({len(terms)}): {', '.join(e['hp']['label'] for e in terms)}")
            else:
                lines.append(f"- {TITLES[name]} ({len(terms)}):")
                lines.extend(f"  - {_said(e)}" for e in terms)
    return lines
