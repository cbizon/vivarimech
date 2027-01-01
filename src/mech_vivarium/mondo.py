"""MONDO's exact matches to OMIM and Orphanet, as two datasets: what ties a condition's MONDO term to its disease ids.

A condition names its disease by a MONDO term and carries the OMIM and Orphanet ids the HPO annotation file uses
(``xrefs``). Nothing in the HPO files joins the two, so the join is taken from MONDO itself: the two mapping files
the MONDO project keeps in its repository, one row per MONDO term and exactly matching OMIM or Orphanet id, with the
term's label. They are about 1.5 MB each, against 53 MB for the whole ontology, and are read at a release tag so the
url names the release. They are recorded the way other datasets are.

A MONDO term with no exact match in either file is not in them, so its label cannot be checked from here.
"""

import functools
import re

from mech_vivarium import datasets, records

DATASETS = {"dataset-mondo-omim": ("mondo_exactmatch_omim.sssom.tsv", "OMIM"), "dataset-mondo-orphanet": ("mondo_exactmatch_orphanet.sssom.tsv", "Orphanet")}
REPOSITORY = "https://raw.githubusercontent.com/monarch-initiative/mondo"
COLUMNS = ("subject_id", "subject_label", "predicate_id", "object_id")
AS_IN_ANNOTATIONS = {"OMIM": "OMIM", "Orphanet": "ORPHA"}  # the annotation file writes Orphanet ids as ORPHA:905


def import_release(root, release: str, fetch=datasets.fetch) -> list[tuple[dict, str]]:
    """Record the two mapping files as they stand at one release tag, as ``v2026-12-01``."""
    if not re.fullmatch(r"v\d{4}-\d{2}-\d{2}", release):
        raise ValueError(f"a release is named as v2026-12-01, got {release!r}")
    found = []
    for dataset_id, (file, source) in DATASETS.items():
        url = f"{REPOSITORY}/{release}/src/ontology/mappings/{file}"
        content = fetch(url)
        parse(content.decode())  # a file that cannot be read is not recorded
        found.append(datasets.register(
            root, dataset_id, content, name=f"MONDO exact matches to {source}, release {release}", resource="MONDO", url=url, file=file,
            description=f"Each MONDO term with the {source} id it matches exactly, and the term's label.",
            columns=[{"name": "subject_id", "meaning": "the MONDO term"}, {"name": "subject_label", "meaning": "its label"},
                     {"name": "predicate_id", "meaning": "skos:exactMatch"}, {"name": "object_id", "meaning": f"the {source} id"}],
            terms="MONDO is released under CC BY 4.0 (mondo.monarchinitiative.org). The release is named in the url."))
    return found


def parse(text: str) -> list[dict]:
    """The rows of one mapping file. Lines starting ``#`` are the file's own description of itself."""
    lines = [line for line in text.split("\n") if line and not line.startswith("#")]
    header = lines[0].split("\t") if lines else []
    if not set(COLUMNS) <= set(header):
        raise ValueError(f"not a MONDO mapping file: its columns are {header}, expected {list(COLUMNS)} among them")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:]]
    for row in rows:
        if row.get("predicate_id") != "skos:exactMatch" or not re.fullmatch(r"MONDO:\d{7}", row["subject_id"]) or not re.fullmatch(r"(OMIM|Orphanet):\d+", row.get("object_id", "")):
            raise ValueError(f"a row of a MONDO mapping file is not an exact match of a MONDO term to an OMIM or Orphanet id: {row}")
    return rows


def recorded(root) -> bool:
    return all(records.versions(root, "datasets", dataset_id) for dataset_id in DATASETS)


def matches(root) -> dict[str, dict]:
    """Each MONDO term in the recorded files: ``{id: {label, xrefs}}``, the ids written as the annotation file writes them."""
    stored = tuple(records.read(root, "datasets", dataset_id)["sha256"] for dataset_id in DATASETS)
    return _matches(str(root), stored)


@functools.lru_cache(maxsize=2)
def _matches(root: str, sha256s: tuple) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for dataset_id in DATASETS:
        for row in parse(datasets.content(root, records.read(root, "datasets", dataset_id)).decode()):
            source, _, number = row["object_id"].partition(":")
            term = out.setdefault(row["subject_id"], {"label": row["subject_label"], "xrefs": set()})
            if term["label"] != row["subject_label"]:
                raise ValueError(f"{row['subject_id']} has two labels in the recorded MONDO files: {term['label']!r} and {row['subject_label']!r}")
            term["xrefs"].add(f"{AS_IN_ANNOTATIONS[source]}:{number}")
    return out


def faults(root, conditions: list[dict]) -> list[str]:
    """Conditions whose MONDO term does not carry the label or the disease ids the record gives it."""
    with_term = [condition for condition in conditions if condition["mondo"] is not None]
    if not with_term:
        return []
    if not recorded(root):
        return ["the MONDO mapping files are not recorded, so no condition's MONDO term is checked against its label and xrefs: uv run mech import-mondo --release v2026-12-01"]
    known, found = matches(root), []
    for condition in with_term:
        term, given = known.get(condition["mondo"]["id"]), set(condition.get("xrefs") or [])
        if term is None:
            if given:
                found.append(f"{records.ref(condition)}: {condition['mondo']['id']} has no exact OMIM or Orphanet match in the recorded MONDO release, and the record gives {sorted(given)}")
            continue
        if term["label"] != condition["mondo"]["label"]:
            found.append(f"{records.ref(condition)}: {condition['mondo']['id']} is {term['label']!r} in the recorded MONDO release, not {condition['mondo']['label']!r}")
        if term["xrefs"] != given:
            found.append(f"{records.ref(condition)}: {condition['mondo']['id']} matches {sorted(term['xrefs'])} in the recorded MONDO release, and the record gives {sorted(given)}")
    return found
