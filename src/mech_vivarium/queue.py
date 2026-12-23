"""The work queue and the current-state view. Both are derived; neither is stored.

Work is ordered by how much it could change the library, in the design's five
categories:

1. Open conflicts.
2. Assumptions carrying much weight with little attention.
3. Components with a live alternative and no data that separates them.
4. Unsplit passages and untested claims that bear on components shared across diseases.
5. Other unsplit passages and untested claims, then claims the model could not be tested
   against, which is where the model gets wider.

Within a category, items are ordered by a count over the record graph. Nothing here
scores belief.
"""

from mech_vivarium import records
from mech_vivarium.changes import stale_tests
from mech_vivarium.resolutions import conflicts

TERM_GROUPS = ("cell_types", "anatomy", "genes")


def _terms(context: dict) -> set[str]:
    return {term["id"] for group in TERM_GROUPS for term in context.get(group) or []}


def _hardness(attachments: list[dict]) -> int:
    """How close a passage is to data: a value computed from a dataset, then a table row in a
    paper's full text, then other full text."""
    if any(a.get("dataset") for a in attachments):
        return 100  # ahead of any quoted passage, however many components its context matches
    if any(a.get("where") == "table" for a in attachments):
        return 2
    return 1 if any(a.get("resource") == "PMC full text" for a in attachments) else 0


def bears_on(claim: dict, components: list[dict]) -> list[str]:
    """Components whose context shares a cell type, anatomy or gene term with the claim.

    This is the whole of context matching so far: exact identifier overlap.
    """
    terms = _terms(claim["context"])
    return [component["id"] for component in components if terms & _terms(component["context"])]


def _diseases_by_component(root) -> dict[str, set]:
    """Which diseases have been tested against each component."""
    found: dict[str, set] = {}
    for test in records.latest(root, "tests"):
        disease = (test["context"]["source_context"].get("disease") or {}).get("id")
        for reference in test["run"]["depends_on"]:
            found.setdefault(reference.rpartition("@v")[0], set()).add(disease)
    return found


def separating_tests(root, alternative: dict) -> list[dict]:
    """Claims tested against both a component and its alternative, with different outcomes."""
    by_claim: dict[str, dict] = {}
    for test in records.latest(root, "tests"):
        ids = {reference.rpartition("@v")[0] for reference in test["compares"]["model"]}
        for side, component_id in (("base", alternative["alternative_to"]), ("alternative", alternative["id"])):
            if component_id in ids and test["outcome"] != "uninformative":
                by_claim.setdefault(test["compares"]["claim"], {})[side] = test
    return [{"claim": claim, "base": records.ref(sides["base"]), "alternative": records.ref(sides["alternative"])}
            for claim, sides in by_claim.items()
            if len(sides) == 2 and sides["base"]["outcome"] != sides["alternative"]["outcome"]]


def queue(root) -> list[dict]:
    components = records.latest(root, "components")
    items = []

    for conflict in conflicts(root):
        if conflict["open"]:
            items.append({"category": 1, "kind": "conflict", "target": conflict["test"], "score": 1,
                          "why": f"Disagrees with {conflict['claim']}; {len(conflict['resolutions'])} resolutions "
                                 "proposed, none that settles it."
                                 + (f" Cause identified: {', '.join(conflict['cause'])}; no fix available yet."
                                    if conflict["cause"] else "")})

    # A conflict whose cause is identified but not fixed: its resolution's reasoning holds hypotheses
    # about what the model is missing. Draw them out once, so data and structures can be sought.
    mined = {assumption["raised_by"].rpartition("@v")[0] for assumption in records.latest(root, "assumptions")
             if assumption.get("raised_by")}
    open_tests = {conflict["test"].rpartition("@v")[0] for conflict in conflicts(root) if conflict["open"]}
    for resolution in records.latest(root, "resolutions"):
        if (resolution["decision"] == "cause_identified" and resolution["status"] == "accepted"
                and resolution["id"] not in mined
                and open_tests & {reference.rpartition("@v")[0] for reference in resolution["tests"]}):
            items.append({"category": 1, "kind": "hypothesis", "target": records.ref(resolution), "score": 0.5,
                          "why": "A cause was identified for an open conflict and nothing fixes it yet. Its reasoning "
                                 "holds hypotheses about what the model is missing; none has been drawn out."})

    # What the model lacks. Claims that could not be tested are sorted by the one thing each waits
    # on; a need is then ranked by how many claims it would make testable, alongside the conflicts.
    untestable_claims = {test["compares"]["claim"].rpartition("@v")[0]: test for test in records.latest(root, "tests")
                         if test["outcome"] == "uninformative"}
    sorted_claims = set()
    for need in records.latest(root, "needs"):
        sorted_claims |= set(need["claims"])
        waiting = [claim for claim in need["claims"] if claim in untestable_claims]
        if need["kind"] != "out_of_scope" and waiting:
            items.append({"category": 1, "kind": "need", "target": records.ref(need), "score": len(waiting),
                          "why": f"{len(waiting)} claims cannot be tested for lack of {need['name']}: {need['description']}"})
    all_models = records.latest(root, "models")
    first = min(all_models, key=lambda m: (records.read(root, "models", m["id"], 1)["created"], m["id"]))["id"] if all_models else None
    for model in all_models:
        tagged = [claim for claim, test in untestable_claims.items() if claim not in sorted_claims
                  and (test["context"]["source_context"].get("model") or first) == model["id"]]
        if tagged:
            # Its target carries the count, so the item comes back as more claims turn out untestable.
            items.append({"category": 1, "kind": "sort", "target": f"{model['id']}@v{len(tagged)}", "score": 0.6,
                          "why": f"{len(tagged)} claims that could not be tested against {model['id']} have not been "
                                 "sorted by what the model lacks."})

    views = records.assumption_views(root)
    for assumption in records.latest(root, "assumptions"):
        view = views[assumption["id"]]
        weight, attention = len(view["dependents"]), len(view["coverage"])
        if weight:
            items.append({"category": 2, "kind": "assumption", "target": records.ref(assumption),
                          "score": weight / (1 + attention),
                          "why": f"{assumption['kind']} assumption; {weight} records rest on it, {attention} tests "
                                 f"have borne on it, it explains {len(view['explains'])} misfits."})

    disagreeing = {test["id"] for test in records.latest(root, "tests") if test["outcome"] == "disagrees_unresolved"}
    for assumption in records.latest(root, "assumptions"):
        # Only misfits that still stand count: a blamed test that has since been settled asks for nothing.
        blamed = [reference for reference in views[assumption["id"]]["blamed"]
                  if disagreeing & {t.rpartition("@v")[0] for t in records.read_ref(root, "resolutions", reference)["tests"]}]
        offered = [c["id"] for c in components if assumption["id"] in (c.get("differs_by") or [])]
        if blamed and not offered and assumption["applies_to"]:
            items.append({"category": 1, "kind": "structure", "target": records.ref(assumption), "score": len(blamed),
                          "why": f"Named as the cause of {len(blamed)} misfits, and no alternative component drops "
                                 "it. A different structure has to be written before those conflicts can close."})

    for component in components:
        if component.get("adopted_as"):
            continue
        if component.get("alternative_to") and not separating_tests(root, component):
            items.append({"category": 3, "kind": "alternative", "target": records.ref(component), "score": 1,
                          "why": f"Alternative to {component['alternative_to']} "
                                 f"(differs by {component.get('differs_by')}); no claim has been tested against "
                                 "both with different outcomes."})

    tested = {test["compares"]["claim"].rpartition("@v")[0] for test in records.latest(root, "tests")}
    diseases = _diseases_by_component(root)
    for passage in records.latest(root, "passages"):
        if "split" in passage:
            continue
        matched = bears_on(passage, components)
        shared = [component_id for component_id in matched if len(diseases.get(component_id, ())) > 1]
        from_data = any(a.get("dataset") for a in passage["attachments"])
        items.append({"category": 4 if shared or from_data else 5, "kind": "passage", "target": records.ref(passage),
                      # ahead of claims: a passage must be split before it is tested. Harder data first.
                      "score": len(matched) + 0.5 + _hardness(passage["attachments"]),
                      "why": f"A quoted passage whose claims have not been drawn out. Context matches "
                             f"{matched or 'no component'}."})
    for claim in records.latest(root, "claims"):
        if claim["id"] in tested:
            continue
        matched = bears_on(claim, components)
        shared = [component_id for component_id in matched if len(diseases.get(component_id, ())) > 1]
        items.append({"category": 4 if shared or claim["depth"] == 3 else 5, "kind": "claim", "target": records.ref(claim),
                      "score": len(matched) + {3: 100, 1: 2, 0: 1}.get(claim["depth"], 0),
                      "why": f"Untested. Context matches {matched or 'no component'}"
                             f"{'; shared across diseases: ' + str(shared) if shared else ''}."})

    # Claims the model could not be tested against are where it gets wider. One "widen" item per
    # model asks what single addition would reach the most of them; a "gap" item is a claim found
    # untestable against a model that has grown since, which is worth asking again.
    models = records.latest(root, "models")
    untestable = [test for test in records.latest(root, "tests") if test["outcome"] == "uninformative"]
    for model in models:
        if untestable:
            items.append({"category": 5, "kind": "widen", "target": records.ref(model), "score": -1,
                          "why": f"{len(untestable)} claims in the library could not be tested. What one addition to "
                                 f"{model['id']} would make the most of its share testable?"})
    latest_components = {m["id"]: set(m["components"]) for m in models}
    # A component added since is written with particular claims in view; those are asked again first.
    written_for = {reference: component["id"] for component in records.latest(root, "components")
                   for reference in component.get("written_for", [])}
    for test in untestable:
        tested_against = {reference.rpartition("@v")[0] for reference in test["compares"]["model"]}
        grown = [m for m, components in latest_components.items() if tested_against & components and components - tested_against]
        added_for = written_for.get(test["compares"]["claim"])
        aimed = added_for is not None and added_for not in tested_against
        if grown or not models:
            items.append({"category": 5, "kind": "gap", "target": records.ref(test), "score": -1.5 if aimed else -2,
                          "why": f"A claim found untestable before {added_for} was added, which was written with it in view."
                                 if aimed else "A claim found untestable against a model that has grown since."
                                 if grown else "A claim the model could not be tested against."})

    return sorted(items, key=lambda item: (item["category"], -item["score"], item["target"]))


def state_markdown(root) -> str:
    """The always-current view: components, load-bearing assumptions and open work."""
    lines = ["# Library state", "", "## Components", ""]
    for component in records.latest(root, "components"):
        alternative = f" (alternative to {component['alternative_to']})" if component.get("alternative_to") else ""
        lines.append(f"- `{records.ref(component)}`{alternative}: {component['name']}")

    tests = records.latest(root, "tests")
    counts = {}
    for test in tests:
        counts[test["outcome"]] = counts.get(test["outcome"], 0) + 1
    lines += ["", "## Records", "",
              f"- claims: {len(records.latest(root, 'claims'))}",
              f"- tests: {len(tests)} ({', '.join(f'{count} {outcome}' for outcome, count in sorted(counts.items()))})",
              f"- stale tests: {len(stale_tests(root))}",
              f"- assumptions: {len(records.latest(root, 'assumptions'))}",
              f"- accepted changes: {len(records.latest(root, 'changes'))}"]

    lines += ["", "## Open conflicts", ""]
    open_conflicts = [conflict for conflict in conflicts(root) if conflict["open"]]
    for conflict in open_conflicts:
        test = records.read_ref(root, "tests", conflict["test"])
        prediction = test["prediction"]
        gave = (f"{prediction[test['method']['arm']]:.3g} in the {test['method']['arm']} arm"
                if test["method"]["kind"] == "value_range" else f"{prediction['ratio']:.3g}x healthy")
        lines.append(f"- `{conflict['test']}`: {prediction['observable']} expected {test['observed']['expected']}, "
                     f"model gave {gave}. Claim: \"{test['observed']['statement'][:120]}\"")
    if not open_conflicts:
        lines.append("None.")

    lines += ["", "## Load-bearing assumptions", "", "| weight | attention | explains | kind | assumption |",
              "|---|---|---|---|---|"]
    rows = []
    views = records.assumption_views(root)
    for assumption in records.latest(root, "assumptions"):
        view = views[assumption["id"]]
        rows.append((len(view["dependents"]), len(view["coverage"]), len(view["explains"]), assumption))
    for weight, attention, explains, assumption in sorted(rows, key=lambda row: (-row[0], row[1], row[3]["id"]))[:15]:
        lines.append(f"| {weight} | {attention} | {explains} | {assumption['kind']} | {assumption['claim'][:110]} |")

    items = queue(root)
    lines += ["", "## Open work", ""]
    for category in range(1, 6):
        lines.append(f"- category {category}: {sum(1 for item in items if item['category'] == category)}")
    return "\n".join(lines) + "\n"
