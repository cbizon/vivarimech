"""One-off migration: from "a quoted sentence is a claim" to passages and atomic claims.

The first import made one claim per quoted sentence per place it was cited, so a
sentence saying three things, cited six times, was six claims each tested on one
part. This turns each distinct quote into one passage, has its atomic claims drawn
out, and carries the stored tests over to the claim each one actually tested.

Nothing is deleted. An old claim gets a new version marked ``superseded_by`` its
passage, and its tests stay as history; ``records.latest`` leaves both out.
"""

from mech_vivarium import passages, records
from mech_vivarium.runner import run_metadata, run_test


def old_claims(root) -> list[dict]:
    """Claims that are a whole quote: not drawn from a passage, not superseded, not a model's own assertion."""
    return [claim for claim in records.latest(root, "claims")
            if "passage" not in claim and claim["source"].get("via", {}).get("resource") != "BioModels"]


def passages_from_claims(root) -> dict[str, list[str]]:
    """Write a passage for each distinct quote among the old claims. Returns passage id -> old claim ids."""
    grouped: dict[str, list[str]] = {}
    for claim in old_claims(root):
        via = claim["source"].get("via", {})
        context = {key: value for key, value in claim["context"].items() if key != "evidence_source"}
        passage, _ = passages.add_passage(
            root, claim["statement"], {"reference": claim["source"]["reference"], "title": claim["source"].get("title")},
            {**via, "about": claim["about"], "supports": claim.get("supports"),
             "evidence_source": claim["context"].get("evidence_source"), "explanation": claim["strength"],
             "was_claim": records.ref(claim)},
            context, claim["assumptions"])
        grouped.setdefault(passage["id"], []).append(claim["id"])
    return grouped


def earlier_tests(root, claim_ids: list[str]) -> list[dict]:
    """The stored tests of some old claims, as the splitter is shown them."""
    return [{"id": test["id"], "observable": (test["prediction"] or {}).get("observable"),
             "expected": test["observed"]["expected"],
             "reading": test["observed"]["reading"] or test.get("uninformative_because")}
            for test in records.latest(root, "tests")
            if test["compares"]["claim"].rpartition("@v")[0] in claim_ids]


def carry_over(root, passage_id: str, claim_ids: list[str], decision: dict) -> dict:
    """Apply a split to a migrated passage, supersede its old claims and re-run their tests.

    ``decision`` is a split whose claims may each name, under ``tests``, the old tests
    that tested them.
    """
    passage = records.read(root, "passages", passage_id)
    old_tests = {test["id"]: test for test in records.latest(root, "tests")
                 if test["compares"]["claim"].rpartition("@v")[0] in claim_ids}
    passages.apply_split(root, passage, decision)
    by_statement = {claim["statement"]: claim for claim in passages.claims_of(root, passage_id)}

    carried, mapped = [], set()
    for item in decision["claims"]:
        claim = by_statement.get(passages.squash(item["statement"]))
        for test_id in item.get("tests") or []:
            if claim is None or test_id not in old_tests or test_id in mapped:
                continue
            mapped.add(test_id)
            old = old_tests[test_id]
            rerun = run_test(root, {**old["run"]["inputs"]["spec"], "claim": claim["id"]})
            carried.append({"from": records.ref(old), "to": records.ref(rerun), "claim": records.ref(claim),
                            "outcome_before": old["outcome"], "outcome_after": rerun["outcome"]})

    for claim_id in claim_ids:
        records.append(root, "claims", {**records.read(root, "claims", claim_id),
                                        "superseded_by": records.ref(records.read(root, "passages", passage_id))})

    # A resolution of an old test still applies to the test that replaces it.
    replaced = {entry["from"].rpartition("@v")[0]: entry["to"] for entry in carried}
    for resolution in records.latest(root, "resolutions"):
        added = [replaced[reference.rpartition("@v")[0]] for reference in resolution["tests"]
                 if reference.rpartition("@v")[0] in replaced and replaced[reference.rpartition("@v")[0]] not in resolution["tests"]]
        if added:
            records.append(root, "resolutions", {**resolution, "tests": [*resolution["tests"], *added]})
    # A conflict the worker already left open should not look new to it.
    worked = {work["item"]["target"].rpartition("@v")[0] for work in records.latest(root, "work")
              if work["item"]["kind"] == "conflict"}
    for entry in carried:
        if entry["from"].rpartition("@v")[0] in worked and entry["outcome_after"] == "disagrees_unresolved":
            item = {"category": 1, "kind": "conflict", "target": entry["to"], "score": 1,
                    "why": f"Carried over from {entry['from']} when its claim was replaced by atomic claims."}
            records.append(root, "work", {
                "id": f"work-migrated-{entry['to'].rpartition('@v')[0]}", "item": item, "fingerprint": "migrated",
                "actions": [], "notes": f"Not new work. {entry['from']} was already worked; this marks its replacement.",
                "llm": {"calls": 0, "cost_usd": 0.0, "models": []}, "run": run_metadata(),
            })
    return {"passage": passage_id, "claims": [records.ref(c) for c in passages.claims_of(root, passage_id)],
            "superseded": claim_ids, "carried": carried,
            "tests_not_carried": sorted(set(old_tests) - mapped)}
