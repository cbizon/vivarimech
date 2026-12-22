"""Import DisMech evidence blocks as claim records.

Every ``evidence`` list in a disorder YAML hangs off a node: a mechanism, a
biochemical finding, a treatment, a causal link. Each block in the list becomes one
claim. The claim keeps the quoted snippet as its statement, the node it supports or
refutes as ``about``, and the ontology terms found on the node and its ancestors as
context.

``evidence_source`` says what kind of system the evidence came from. When that is
not the system the target model describes, using the claim takes a bridging
assumption. The assumption is written at import, not left for a conflict to expose.
"""

import datetime
import hashlib
import re
import urllib.request
from pathlib import Path

import yaml

from mech_vivarium import records

# DisMech evidence_source -> claim kind. A snippet is a sentence from a paper, never
# the data, so nothing imports as a measurement.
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
    "COMPUTATIONAL": (
        "A computational result about {about} ({disease}) is evidence independent of this model.",
        "The source model shares structure or inherited parameters with this one, and agreement between them is "
        "one result counted twice.",
    ),
}

TERM_FIELDS = {
    "cell_types": "cell_types", "locations": "anatomy", "gene": "genes", "genes": "genes",
    "biological_processes": "biological_processes", "molecular_functions": "molecular_functions",
    "cellular_components": "cellular_components",
}


def fetch_disorder(name: str, commit: str, directory) -> Path:
    """Download ``kb/disorders/<name>.yaml`` from monarch-initiative/dismech at a commit."""
    url = f"https://raw.githubusercontent.com/monarch-initiative/dismech/{commit}/kb/disorders/{name}.yaml"
    path = Path(directory) / f"{name}.yaml"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mech-prototype"}), timeout=60) as response:
        path.write_bytes(response.read())
    return path


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _label(node: dict, key) -> str:
    for field in ("name", "target", "hypothesis_label", "phase", "population"):
        if isinstance(node.get(field), str):
            return node[field]
    return str(key)


def evidence_blocks(document: dict):
    """Yield ``(path, ancestors, block)`` for every evidence block in a disorder YAML.

    ``path`` is the YAML path of the block. ``ancestors`` is the chain of nodes from
    the top-level entry down to the node the evidence hangs off.
    """
    def walk(value, path, ancestors):
        if isinstance(value, dict):
            chain = [*ancestors, (path[-1] if path else "", value)] if path else []
            for index, block in enumerate(value.get("evidence") or []):
                yield [*path, "evidence", index], chain, block
            for key, child in value.items():
                if key != "evidence":
                    yield from walk(child, [*path, key], chain)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, [*path, index], ancestors)

    yield from walk(document, [], [])


def _terms(nodes: list[dict]) -> dict:
    """Ontology terms on the nodes, grouped the way component contexts group them."""
    found: dict[str, list] = {}
    for node in nodes:
        for field, group in TERM_FIELDS.items():
            entries = node.get(field) or []
            for entry in [entries] if isinstance(entries, dict) else entries:
                term = entry.get("term")
                if term and term not in found.setdefault(group, []):
                    found[group].append({"id": term["id"], "label": term["label"]})
    return found


def _disease(document: dict) -> dict:
    """The disorder's MONDO term. Older files carry it under ``mappings`` instead."""
    term = document["disease_term"].get("term")
    if term is None:
        term = document["mappings"]["mondo_mappings"][0]["term"]
    return {"id": term["id"], "label": term["label"]}


def import_evidence(source: Path, commit: str, root, target_species: dict, select: list[str]) -> dict:
    """Write claims (and implied bridging assumptions) for the selected evidence blocks.

    ``select`` is a list of YAML path prefixes such as ``biochemical/0`` or
    ``pathophysiology/1/evidence/3``. Blocks already imported are skipped, so the
    import can be repeated.
    """
    text = Path(source).read_text()
    document = yaml.safe_load(text)
    disease = _disease(document)
    today = datetime.date.today().isoformat()
    written = {"claims": [], "assumptions": [], "skipped": []}
    matched = set()

    for path, chain, block in evidence_blocks(document):
        path_text = "/".join(str(part) for part in path)
        hits = [prefix for prefix in select if path_text == prefix or path_text.startswith(prefix + "/")]
        if not hits:
            continue
        matched.update(hits)
        nodes = [node for _, node in chain]
        node = nodes[-1]
        labels = [_label(n, key) for key, n in chain]
        section = path[0]
        evidence_source = block.get("evidence_source")
        if evidence_source not in CLAIM_KIND:
            raise ValueError(f"{path_text}: unknown evidence_source {evidence_source!r}")
        identity = "|".join([Path(source).stem, section, *labels, block["reference"], block["snippet"]])
        claim_id = f"claim-dismech-{hashlib.sha1(identity.encode()).hexdigest()[:10]}"
        if records.versions(root, "claims", claim_id):
            written["skipped"].append(claim_id)
            continue

        assumptions = []
        if evidence_source in BRIDGES:
            about = f"{section}: {labels[0]}"
            key = hashlib.sha1(f"{evidence_source}|{disease['id']}|{about}|{target_species['id']}".encode()).hexdigest()[:8]
            assumption_id = f"assume-bridge-{_slug(evidence_source)}-{key}"
            if not records.versions(root, "assumptions", assumption_id):
                claim_text, alternative = BRIDGES[evidence_source]
                fill = {"about": f"'{labels[0]}'", "disease": disease["label"], "species": target_species["label"]}
                records.append(root, "assumptions", {
                    "id": assumption_id,
                    "claim": claim_text.format(**fill),
                    "kind": "bridging",
                    "context": {"disease": disease, "species": target_species, "evidence_source": evidence_source,
                                **_terms(nodes[:1])},
                    "applies_to": [],
                    "evidence": {"for": [], "against": []},
                    "alternative": alternative.format(**fill),
                    "standing": f"Unexamined. Written at import because DisMech tags this evidence {evidence_source} "
                                "and the target model is in-vivo human. DisMech does not structure the source "
                                "organism or cell system, so the bridge is no more specific than that.",
                    "created": today,
                })
                written["assumptions"].append(assumption_id)
            assumptions.append(assumption_id)

        about = {"path": "/".join(str(part) for part in path[:-2]), "section": section, "labels": labels}
        for field in ("description", "interpretation", "presence", "direction", "relationship", "notes"):
            if field in node:
                about[field] = node[field].strip() if isinstance(node[field], str) else node[field]
        strength = (
            f"DisMech evidence_source: {evidence_source or 'not given'}. "
            f"Directness: {block.get('directness') or 'not given'}. "
            "The statement is a quoted sentence from the source, not its data, and the claim kind was assigned "
            "from evidence_source alone. Nobody has assessed how well the source supports the sentence.\n"
            f"Curator's explanation: {' '.join(block.get('explanation', 'none').split())}"
        )
        records.append(root, "claims", {
            "id": claim_id,
            "statement": " ".join(block["snippet"].split()),
            "kind": CLAIM_KIND[evidence_source],
            "source": {
                "reference": block["reference"],
                "title": block.get("reference_title"),
                "via": {"resource": "monarch-initiative/dismech", "commit": commit,
                        "file": f"kb/disorders/{Path(source).name}",
                        "sha256": hashlib.sha256(text.encode()).hexdigest(), "path": path_text},
            },
            "supports": block["supports"],
            "about": about,
            "context": {"disease": disease, "evidence_source": evidence_source,
                        "species": target_species if evidence_source == "HUMAN_CLINICAL" else None,
                        **_terms(nodes)},
            "data": None,
            "depth": "unknown",
            "strength": strength,
            "assumptions": assumptions,
            "created": today,
        })
        written["claims"].append(claim_id)

    unmatched = set(select) - matched
    if unmatched:
        raise KeyError(f"no evidence blocks under {sorted(unmatched)} in {source}")
    return written
