"""Sorting untestable claims into needs by rules written by hand.

The worker sorts claims by asking a model (``worker.sort_needs``). This is the other route: a
person writes the list of needs, each with the words that mark a claim as waiting on it, and
the rules are applied as written. The first need whose pattern matches a claim's statement
takes it; a claim that matches none is left unsorted for a person to read.
"""

import datetime
import re

from mech_vivarium import records
from mech_vivarium.worker import unsorted_claims


def need_id(model_id: str, name: str) -> str:
    return f"need-{model_id}-" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def sort_by_rules(root, model_id: str, rules: list[dict], write: bool = True) -> dict:
    """Returns ``{"sorted": {need name: [claim ids]}, "unsorted": [{"id", "statement"}]}``."""
    compiled = [(rule, re.compile(rule["pattern"], re.IGNORECASE)) for rule in rules]
    found: dict[str, list[str]] = {rule["name"]: [] for rule in rules}
    unsorted = []
    for test in unsorted_claims(root, model_id):
        claim, statement = test["compares"]["claim"].rpartition("@v")[0], test["observed"]["statement"]
        rule = next((rule for rule, pattern in compiled if pattern.search(statement)), None)
        if rule is None:
            unsorted.append({"id": claim, "statement": statement})
        else:
            found[rule["name"]].append(claim)
    if write:
        for rule in rules:
            if not found[rule["name"]]:
                continue
            identifier = need_id(model_id, rule["name"])
            existing = records.read(root, "needs", identifier)["claims"] if records.versions(root, "needs", identifier) else []
            records.append(root, "needs", {
                "id": identifier, "name": rule["name"], "kind": rule["kind"], "description": rule["description"],
                "claims": sorted({*existing, *found[rule["name"]]}), "model": model_id,
                "created": datetime.date.today().isoformat()})
    return {"sorted": found, "unsorted": unsorted}
