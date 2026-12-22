"""Import DisMech evidence blocks as passages.

Every ``evidence`` list in a disorder YAML hangs off a node: a mechanism, a
biochemical finding, a treatment, a causal link. Each block quotes a sentence from a
paper. The quote becomes a passage, and the node it was cited for becomes an
attachment on that passage, with the ontology terms found on the node and its
ancestors as context. One sentence cited from six nodes is one passage.

``evidence_source`` says what kind of system the evidence came from. When that is
not the system the target model describes, using it takes a bridging assumption. The
assumption is written at import, not left for a conflict to expose.
"""

import hashlib
import re
import urllib.request
from pathlib import Path

import yaml

from mech_vivarium import passages, records
from mech_vivarium.passages import BRIDGES, CLAIM_KIND  # noqa: F401  (imported from here by other modules)

HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}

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


def import_evidence(source: Path, commit: str, root, target_species: dict, select: list[str], model: str | None = None) -> dict:
    """Write a passage (and the implied bridging assumption) for each selected evidence block.

    ``select`` is a list of YAML path prefixes such as ``biochemical/0`` or
    ``pathophysiology/1/evidence/3``. The same quote cited from several nodes is one
    passage with several attachments. Repeating an import changes nothing.

    Passages are not claims yet. Drawing the claims out of a passage is the worker's
    next step.
    """
    text = Path(source).read_text()
    document = yaml.safe_load(text)
    disease = _disease(document)
    written = {"passages": [], "updated": [], "assumptions": [], "skipped": []}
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

        topic = f"{section}: {labels[0]}"
        key = hashlib.sha1(f"{evidence_source}|{disease['id']}|{topic}|{target_species['id']}".encode()).hexdigest()[:8]
        assumption_id, new = passages.bridging_assumption(
            root, evidence_source, f"'{labels[0]}'", disease["label"], target_species, key,
            {"disease": disease, **_terms(nodes[:1])},
            f"Unexamined. Written at import because DisMech tags this evidence {evidence_source} and the target "
            "model is in-vivo human. DisMech does not structure the source organism or cell system, so the "
            "bridge is no more specific than that.")
        if new:
            written["assumptions"].append(assumption_id)
        carried = [assumption_id] if assumption_id else []
        if evidence_source == "HUMAN_CLINICAL" and target_species["id"] != "NCBITaxon:9606":
            # Human evidence for a model of another species needs the bridge the other way too.
            cross, new = passages.bridging_assumption(
                root, "HUMAN_TO_MODEL", f"'{labels[0]}'", disease["label"], target_species, key,
                {"disease": disease, **_terms(nodes[:1])},
                f"Unexamined. Written at import because this human evidence is being used for a model of "
                f"{target_species['label']}.")
            if new:
                written["assumptions"].append(cross)
            carried.append(cross)

        about = {"path": "/".join(str(part) for part in path[:-2]), "section": section, "labels": labels}
        for field in ("description", "interpretation", "presence", "direction", "relationship", "notes"):
            if field in node:
                about[field] = node[field].strip() if isinstance(node[field], str) else node[field]
        passage, status = passages.add_passage(
            root, block["snippet"],
            {"reference": block["reference"], "title": block.get("reference_title")},
            {"resource": "monarch-initiative/dismech", "commit": commit, "file": f"kb/disorders/{Path(source).name}",
             "sha256": hashlib.sha256(text.encode()).hexdigest(), "path": path_text, "about": about,
             "supports": block["supports"], "evidence_source": evidence_source,
             "directness": block.get("directness"), "explanation": " ".join(block.get("explanation", "").split())},
            {"disease": disease, "species": HUMAN if evidence_source == "HUMAN_CLINICAL" else None,
             **({"model": model} if model else {}), **_terms(nodes)},
            carried)
        key = {"new": "passages", "updated": "updated", "unchanged": "skipped"}[status]
        if passage["id"] not in written[key]:
            written[key].append(passage["id"])

    unmatched = set(select) - matched
    if unmatched:
        raise KeyError(f"no evidence blocks under {sorted(unmatched)} in {source}")
    return written
