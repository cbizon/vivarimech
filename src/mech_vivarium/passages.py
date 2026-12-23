"""Passages and the atomic claims drawn from them.

A passage is quoted text from a source, stored once however many times it was cited.
A claim is one proposition that the passage makes, tied to the exact words it rests
on. A sentence that says three things is one passage with three claims, and each
claim has its own tests. Whether the sentence is "supported" is then a roll-up: which
of its claims were tested, and how each came out.

Splitting a passage into claims takes judgement and is done by the worker; this
module applies a split it is handed. A claim whose ``span`` is not verbatim in the
passage is dropped.
"""

import datetime
import hashlib
import re

from mech_vivarium import records

# evidence_source -> claim kind. A quoted sentence is never the data, so nothing is a measurement.
CLAIM_KIND = {
    "HUMAN_CLINICAL": "derived_result",
    "MODEL_ORGANISM": "derived_result",
    "IN_VITRO": "derived_result",
    "COMPUTATIONAL": "derived_result",
    "OTHER": "assertion",
    None: "assertion",
}

# evidence_source -> the bridge its use in an in-vivo model of the target species implies.
BRIDGES = {
    "MODEL_ORGANISM": (
        "What was found in a model organism about {about} ({disease}) holds in {species} in vivo.",
        "The mechanism differs between the source organism and {species}, and the finding constrains only the "
        "source organism.",
    ),
    "IN_VITRO": (
        "What was found in a cell or in-vitro system about {about} ({disease}) holds for the corresponding cells "
        "in {species} in vivo.",
        "The in-vitro system does not behave like the in-vivo cell (expression level, culture conditions, missing "
        "neighbours), and the finding constrains only that system.",
    ),
    "HUMAN_CLINICAL": (
        "A clinical or population observation about {about} ({disease}) reflects the mechanism the model "
        "represents, in the individuals the model stands for.",
        "The observation reflects case mix, treatment, disease stage or diagnostic selection, not the mechanism.",
    ),
    # Human evidence used in a model of another species.
    "HUMAN_TO_MODEL": (
        "What was observed in humans about {about} ({disease}) holds in {species}, the species the model describes.",
        "The human finding does not carry over to {species}: the mechanism, its regulation or its scale differs.",
    ),
    "COMPUTATIONAL": (
        "A computational result about {about} ({disease}) is evidence independent of this model.",
        "The source model shares structure or inherited parameters with this one, and agreement between them is "
        "one result counted twice.",
    ),
}


def _today() -> str:
    return datetime.date.today().isoformat()


def squash(text: str) -> str:
    return " ".join(text.split())


def passage_id(reference: str, text: str) -> str:
    return f"passage-{hashlib.sha1(f'{reference}|{squash(text)}'.encode()).hexdigest()[:10]}"


def merge_context(a: dict, b: dict) -> dict:
    """Union of two contexts: term lists are merged, and the first non-empty scalar wins."""
    merged = dict(a)
    for key, value in b.items():
        if isinstance(value, list) and isinstance(merged.get(key), list):
            merged[key] = merged[key] + [item for item in value if item not in merged[key]]
        elif merged.get(key) is None:
            merged[key] = value
    return merged


def add_passage(root, text: str, source: dict, attachment: dict, context: dict, assumptions: list[str]) -> tuple[dict, str]:
    """Store a passage, or record one more place it was cited from.

    Returns the passage and ``"new"``, ``"updated"`` (an attachment was added) or
    ``"unchanged"``.
    """
    text = squash(text)
    identifier = passage_id(source["reference"], text)
    if not records.versions(root, "passages", identifier):
        return records.append(root, "passages", {
            "id": identifier, "text": text, "source": source, "attachments": [attachment], "context": context,
            "assumptions": sorted(set(assumptions)), "created": _today(),
        }), "new"
    existing = records.read(root, "passages", identifier)
    if attachment in existing["attachments"]:
        return existing, "unchanged"
    return records.append(root, "passages", {
        **existing, "attachments": [*existing["attachments"], attachment],
        "context": merge_context(existing["context"], context),
        "assumptions": sorted({*existing["assumptions"], *assumptions}), "created": _today(),
    }), "updated"


def bridging_assumption(root, evidence_source, about: str, disease_label: str, species: dict, key: str,
                        context: dict, standing: str) -> tuple[str | None, bool]:
    """The bridging assumption that using this kind of evidence implies. Returns ``(id, was_written)``."""
    if evidence_source not in BRIDGES:
        return None, False
    slug = re.sub(r"[^a-z0-9]+", "-", evidence_source.lower()).strip("-")
    assumption_id = f"assume-bridge-{slug}-{key}"
    if records.versions(root, "assumptions", assumption_id):
        return assumption_id, False
    claim_text, alternative = BRIDGES[evidence_source]
    fill = {"about": about, "disease": disease_label, "species": species["label"]}
    records.append(root, "assumptions", {
        "id": assumption_id, "claim": claim_text.format(**fill), "kind": "bridging",
        "context": {**context, "species": species, "evidence_source": evidence_source},
        "applies_to": [], "evidence": {"for": [], "against": []}, "alternative": alternative.format(**fill),
        "standing": standing, "created": _today(),
    })
    return assumption_id, True


def _depth(attachment: dict, span: str):
    """Provenance depth of a claim: 3 for a value computed from a retrieved dataset, 1 for a table
    in the paper, 0 for a number in running text."""
    if attachment.get("dataset"):
        return 3
    if attachment.get("where") == "table":
        return 1
    if attachment.get("resource") in ("PubMed abstract", "PMC full text") and re.search(r"\d", span):
        return 0
    return "unknown"


def unsplit(root) -> list[dict]:
    return [passage for passage in records.latest(root, "passages") if "split" not in passage]


def claims_of(root, passage_id_: str) -> list[dict]:
    return [claim for claim in records.latest(root, "claims")
            if claim.get("passage", "").rpartition("@v")[0] == passage_id_]


def apply_split(root, passage: dict, decision: dict) -> list[dict]:
    """Write the atomic claims a split names, and record the split on the passage.

    ``decision`` is ``{"claims": [{"statement", "span", "attachments": [indexes]}], "note"}``.
    """
    actions, kept, rejected = [], [], []
    for item in decision["claims"]:
        span = squash(item["span"])
        if span not in passage["text"]:
            rejected.append({"statement": item["statement"], "span": span, "why": "span is not verbatim in the passage"})
            continue
        indexes = [index for index in item.get("attachments") or [] if 0 <= index < len(passage["attachments"])]
        matched = [passage["attachments"][index] for index in indexes] or passage["attachments"]
        evidence_source = next((a.get("evidence_source") for a in matched if a.get("evidence_source")), None)
        statement = squash(item["statement"])
        claim_id = f"claim-{hashlib.sha1(f'{passage['id']}|{statement}'.encode()).hexdigest()[:10]}"
        if records.versions(root, "claims", claim_id):
            kept.append(f"{claim_id}@v{records.versions(root, 'claims', claim_id)[-1]}")
            continue
        notes = [squash(a["explanation"]) for a in matched if a.get("explanation")]
        claim = records.append(root, "claims", {
            "id": claim_id, "statement": statement, "kind": CLAIM_KIND[evidence_source],
            "source": {**passage["source"], "via": {"resource": matched[0].get("resource"), "passage": records.ref(passage)}},
            "passage": records.ref(passage), "span": span,
            "about": {"attachments": indexes, "cited_for": [a["about"] for a in matched if a.get("about")]},
            "context": {**passage["context"], "evidence_source": evidence_source,
                        "species": passage["context"].get("species")},
            "data": None,
            "depth": _depth(matched[0], span),
            "strength": "One proposition drawn from a quoted passage; the words it rests on are in span. "
                        + ("The passage is a line of a table in the paper's full text, which is as close to the "
                           "data as the paper gets. " if matched[0].get("where") == "table" else
                           "The passage is from the paper's full text. " if matched[0].get("resource") == "PMC full text" else
                           "The passage is a sentence from the source, not its data, and the source itself was not read. ")
                        + f"Evidence source: {evidence_source or 'not given'}."
                        + (f"\nWhy it was cited: {' | '.join(notes)}" if notes else ""),
            "assumptions": passage["assumptions"], "created": _today(),
        })
        kept.append(records.ref(claim))
        actions.append({"wrote": "claim", "ref": records.ref(claim)})
    updated = records.append(root, "passages", {
        **records.read(root, "passages", passage["id"]),
        "split": {"claims": kept, "rejected": rejected, "note": decision.get("note", "")}, "created": _today(),
    })
    actions.append({"wrote": "passage", "ref": records.ref(updated), "claims": len(kept), "rejected": len(rejected)})
    return actions
