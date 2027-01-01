"""The Human Phenotype Ontology as two datasets: which phenotypes each disease is annotated with, and the terms.

Both files come from one release of the HPO project (github.com/obophenotype/human-phenotype-ontology) and are
recorded the way other datasets are: where the file is, when it was read and its hash, with the bytes kept in the cache.

- ``phenotype.hpoa``: one row per disease and term, with the qualifiers the curators gave it. A disease is named by its
  OMIM, Orphanet or DECIPHER id, not by a MONDO id, which is why a condition record carries those ids.
- ``hp.obo``: every term's label and parents. The annotation file has no labels, and whether a term a rule shows
  answers a term a disease is annotated with depends on which is the more general.
"""

import functools
import re

from mech_vivarium import datasets, records

ANNOTATIONS, ONTOLOGY = "dataset-hpo-annotations", "dataset-hpo-ontology"
RELEASES = "https://github.com/obophenotype/human-phenotype-ontology/releases/download"
COLUMNS = ("database_id", "disease_name", "qualifier", "hpo_id", "reference", "evidence", "onset", "frequency", "sex",
           "modifier", "aspect", "biocuration")
ROOT = "HP:0000118"  # Phenotypic abnormality; its children are the organ systems
# The share of patients each frequency term stands for, as the ontology defines the terms: (from, to).
FREQUENCY_TERMS = {"HP:0040280": (1.0, 1.0), "HP:0040281": (0.8, 0.99), "HP:0040282": (0.3, 0.79),
                   "HP:0040283": (0.05, 0.29), "HP:0040284": (0.01, 0.04), "HP:0040285": (0.0, 0.0)}


def import_release(root, release: str, fetch=datasets.fetch) -> list[tuple[dict, str]]:
    """Record the annotation file and the ontology of one release, as ``v2026-12-09``."""
    if not re.fullmatch(r"v\d{4}-\d{2}-\d{2}", release):
        raise ValueError(f"a release is named as v2026-12-09, got {release!r}")
    terms = "Used under the HPO licence (hpo.jax.org/license). The release is named in the url."
    found = []
    for dataset_id, file, name, description, columns in (
            (ANNOTATIONS, "phenotype.hpoa", "HPO disease annotations",
             "Which phenotype terms each OMIM, Orphanet and DECIPHER disease is annotated with, one row per disease, "
             "term and source, with the curators' qualifiers.",
             [{"name": "database_id", "meaning": "the disease, as OMIM:277900 or ORPHA:905"},
              {"name": "qualifier", "meaning": "NOT when the disease is annotated as not having the term"},
              {"name": "hpo_id", "meaning": "the term"},
              {"name": "onset", "meaning": "an HP onset term, or empty"},
              {"name": "frequency", "meaning": "an HP frequency term, a count as 7/13, a percentage, or empty"},
              {"name": "sex", "meaning": "MALE or FEMALE when the annotation holds for one sex only"},
              {"name": "aspect", "meaning": "P phenotypic abnormality, I inheritance, C course, M modifier, H history"}]),
            (ONTOLOGY, "hp.obo", "HPO terms",
             "Every term of the Human Phenotype Ontology with its label and its parents.",
             [{"name": "id", "meaning": "the term"}, {"name": "name", "meaning": "its label"},
              {"name": "is_a", "meaning": "each parent term"}])):
        url = f"{RELEASES}/{release}/{file}"
        found.append(datasets.register(root, dataset_id, fetch(url), name=f"{name}, release {release}", resource="HPO", url=url,
                                       file=file, description=description, columns=columns, terms=terms))
    return found


def release(dataset: dict) -> str:
    return dataset["url"].split("/")[-2]


# --- reading the files ------------------------------------------------------------

def parse_annotations(text: str) -> list[dict]:
    """The rows of a ``phenotype.hpoa`` file."""
    lines = [line for line in text.split("\n") if line and not line.startswith("#")]
    if not lines or tuple(lines[0].split("\t")) != COLUMNS:
        raise ValueError(f"not a phenotype.hpoa file: its columns are {lines[0].split(chr(9)) if lines else []}, expected {list(COLUMNS)}")
    rows = []
    for line in lines[1:]:
        cells = line.split("\t")
        if len(cells) != len(COLUMNS):
            raise ValueError(f"a row of phenotype.hpoa has {len(cells)} cells, expected {len(COLUMNS)}: {line[:120]!r}")
        rows.append(dict(zip(COLUMNS, cells)))
    return rows


def bare(value: str) -> str:
    """A tag's value without what the OBO format lets follow it: a trailing modifier in braces and a ``!`` comment.

    ``is_a: HP:0030991 {xref="PMID:3972225"} ! Sclerosing cholangitis`` has the value ``HP:0030991``. Any tag may
    carry either, so every value that is used goes through here. A brace or ``!`` written with a backslash is text.
    """
    value = re.sub(r"(?<!\\)\s!(\s.*)?$", "", value)
    return re.sub(r"\s*(?<!\\)\{[^{}]*\}\s*$", "", value).strip()


def parse_ontology(text: str) -> dict[str, dict]:
    """The terms of an ``hp.obo`` file: ``{id: {label, parents, obsolete}}``.

    Raises if a term's id or a parent is not a term id, or a parent is not a term of the file: a parent that was
    read wrongly would otherwise surface only when something asks for the ancestors of a term under it.
    """
    terms = {}
    for stanza in text.split("\n[Term]\n")[1:]:
        stanza = stanza.split("\n[Typedef]")[0]
        fields: dict[str, list[str]] = {}
        for line in stanza.split("\n"):
            key, separator, value = line.partition(": ")
            if separator and key in ("id", "name", "is_a", "is_obsolete"):
                fields.setdefault(key, []).append(bare(value))
        if "id" not in fields or "name" not in fields:
            raise ValueError(f"a term of hp.obo has no id or no name: {stanza[:120]!r}")
        not_ids = [value for value in (*fields["id"], *fields.get("is_a", [])) if not re.fullmatch(r"[A-Za-z_]+:\d+", value)]
        if not_ids or fields.get("is_obsolete", ["true"])[0] not in ("true", "false"):
            raise ValueError(f"a term of hp.obo has an id, parent or is_obsolete that cannot be read: {not_ids or fields['is_obsolete']} in {stanza[:120]!r}")
        terms[fields["id"][0]] = {"label": fields["name"][0], "parents": fields.get("is_a", []), "obsolete": fields.get("is_obsolete") == ["true"]}
    if ROOT not in terms:
        raise ValueError(f"not an hp.obo file: it has no {ROOT}")
    orphans = sorted({(term_id, parent) for term_id, term in terms.items() for parent in term["parents"] if parent not in terms})
    if orphans:
        raise ValueError(f"hp.obo names parents that are not terms of the file: {orphans[:5]}")
    return terms


def ancestors(terms: dict[str, dict], term_id: str) -> set[str]:
    """The term and every term above it."""
    found, waiting = set(), [term_id]
    while waiting:
        current = waiting.pop()
        if current not in found:
            found.add(current)
            waiting.extend(terms[current]["parents"])
    return found


def systems(terms: dict[str, dict], term_id: str) -> list[str]:
    """The organ systems a term falls under: the children of Phenotypic abnormality above it, by label."""
    return sorted(terms[above]["label"] for above in ancestors(terms, term_id) if ROOT in terms[above]["parents"])


def frequency(cell: str) -> tuple[float, float] | None:
    """A frequency cell as the share of patients it stands for, ``(from, to)``; None when the cell is empty.

    A count is given as the share it comes to whatever its denominator: ``examined`` says how many patients that
    share rests on, which is what decides whether it can be read as a rate at all.
    """
    if not cell:
        return None
    if cell in FREQUENCY_TERMS:
        return FREQUENCY_TERMS[cell]
    count = re.fullmatch(r"(\d+)/(\d+)", cell)
    if count and int(count.group(2)):
        share = int(count.group(1)) / int(count.group(2))
        return (share, share)
    percent = re.fullmatch(r"(\d+(?:\.\d+)?)%", cell)
    if percent:
        return (float(percent.group(1)) / 100, float(percent.group(1)) / 100)
    raise ValueError(f"a frequency is an HP frequency term, a count as 7/13 or a percentage, got {cell!r}")


def examined(cell: str) -> int | None:
    """How many patients a count was taken among: 13 for ``7/13``. None for a cell that is not a count."""
    count = re.fullmatch(r"\d+/(\d+)", cell)
    return int(count.group(1)) if count else None


# --- the recorded release -----------------------------------------------------------

def annotations(root) -> list[dict]:
    dataset = records.read(root, "datasets", ANNOTATIONS)
    return _annotations(str(root), dataset["sha256"])


def ontology(root) -> dict[str, dict]:
    dataset = records.read(root, "datasets", ONTOLOGY)
    return _ontology(str(root), dataset["sha256"])


@functools.lru_cache(maxsize=2)
def _annotations(root: str, sha256: str) -> list[dict]:
    return parse_annotations(datasets.content(root, records.read(root, "datasets", ANNOTATIONS)).decode())


@functools.lru_cache(maxsize=2)
def _ontology(root: str, sha256: str) -> dict[str, dict]:
    return parse_ontology(datasets.content(root, records.read(root, "datasets", ONTOLOGY)).decode())
