"""Resolutions: what was decided about a test, kept apart from the test itself.

A test record says what was compared and what came out. A resolution says what was
made of it, and points at one or more tests:

    id: resolution-...
    tests: [test-...@v1]
    decision: model_unchanged      # model_unchanged | changes_model | constrains | cause_identified
    status: candidate              # candidate | accepted
    reason: prose
    assumptions: [ids]             # the assumptions that explain the misfit
    new_versions: [component@vN]   # for changes_model, once applied
    regression: proposal@vN        # for a changes_model candidate that was not applied

Two decisions name assumptions and mean opposite things:

- ``model_unchanged``: the model is right to stand. The comparison is what is off,
  for example the source's setting does not map onto the model the way the test
  assumed. Accepting it closes the conflict.
- ``cause_identified``: the model is wrong here, and these assumptions are why, but
  there is nothing to change it to yet. Accepting it records the cause and leaves
  the conflict open.

Several candidates can stand against the same test, which is how competing
explanations stay open. A test is an open conflict while its latest version
disagrees and no accepted resolution other than ``cause_identified`` names it. Resolutions match tests by id, so an
accepted explanation still covers the test after it is re-run; if a model change
makes the re-run agree, the test is no longer a conflict at all.

Revising a resolution, including accepting a candidate, is a new version of it.
"""

import datetime

from mech_vivarium import records

DECISIONS = ("model_unchanged", "changes_model", "constrains", "cause_identified")
STATUSES = ("candidate", "accepted")


def _test_id(reference: str) -> str:
    return reference.rpartition("@v")[0]


def resolve(root, resolution: dict) -> dict:
    """Check a resolution against the store and append it."""
    if resolution["decision"] not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}, got {resolution['decision']!r}")
    if resolution["status"] not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}, got {resolution['status']!r}")
    if not resolution["tests"]:
        raise ValueError("a resolution must name at least one test")
    tests = [records.read_ref(root, "tests", reference) for reference in resolution["tests"]]
    assumptions = resolution.get("assumptions") or []
    new_versions = resolution.get("new_versions") or []
    for assumption_id in assumptions:
        records.read(root, "assumptions", assumption_id)
    for reference in new_versions:
        records.read_ref(root, "components", reference)

    if resolution["decision"] in ("model_unchanged", "cause_identified"):
        agreeing = [records.ref(test) for test in tests if test["outcome"] != "disagrees_unresolved"]
        if agreeing:
            raise ValueError(f"{resolution['decision']} explains a disagreement, but {agreeing} do not disagree")
        if not assumptions:
            raise ValueError(f"{resolution['decision']} needs the assumption that explains the misfit")
    regression = resolution.get("regression")
    if regression:
        records.read_ref(root, "regressions", regression)
    if resolution["decision"] == "changes_model":
        if resolution["status"] == "accepted" and not new_versions:
            raise ValueError("an accepted changes_model needs the new component versions")
        if not new_versions and not regression:
            raise ValueError("changes_model needs the new component versions, or the regression report of a "
                             "change that was proposed and not applied")
        # A test keeps its version when the model changes, and read now it shows the model as it is. What the change
        # must differ from is what the test was written against.
        written = [records.read_ref(root, "tests", reference, as_stored=True) for reference in resolution["tests"]]
        tested = {reference for test in written for reference in test["compares"]["model"]}
        if set(new_versions) & tested:
            raise ValueError(f"new_versions {sorted(set(new_versions) & tested)} are the versions the tests ran against")

    return records.append(root, "resolutions", {
        "id": resolution["id"],
        "tests": resolution["tests"],
        "decision": resolution["decision"],
        "status": resolution["status"],
        "reason": resolution["reason"],
        "assumptions": assumptions,
        "new_versions": new_versions,
        **({"regression": regression} if regression else {}),
        "created": datetime.date.today().isoformat(),
    })


def conflicts(root) -> list[dict]:
    """Tests whose latest version disagrees, with the resolutions that name them.

    ``open`` is true while none of those resolutions is accepted, other than a
    ``cause_identified`` one. ``cause`` lists the assumptions such resolutions blame.
    """
    by_test: dict[str, list[dict]] = {}
    for resolution in records.latest(root, "resolutions"):
        for reference in resolution["tests"]:
            by_test.setdefault(_test_id(reference), []).append(resolution)
    # A run against a named alternative is a comparison between models, not a conflict of the model.
    alternatives = {component["id"] for component in records.latest(root, "components") if component.get("alternative_to")}
    found = []
    for test in records.latest(root, "tests"):
        if test["outcome"] != "disagrees_unresolved":
            continue
        if alternatives & {reference.rpartition("@v")[0] for reference in test["compares"]["model"]}:
            continue
        resolutions = by_test.get(test["id"], [])
        found.append({
            "test": records.ref(test),
            "claim": test["compares"]["claim"],
            "open": not any(r["status"] == "accepted" and r["decision"] != "cause_identified" for r in resolutions),
            "cause": sorted({a for r in resolutions if r["status"] == "accepted" and r["decision"] == "cause_identified"
                             for a in r["assumptions"]}),
            "resolutions": [{"resolution": records.ref(r), "decision": r["decision"], "status": r["status"]}
                            for r in resolutions],
        })
    return found
