"""Datasets: files retrieved from a source, and the observations computed from them.

A dataset record says where a file came from, when it was read and what its hash is. The
file is kept in a cache beside the library, outside Git; the record's hash pins what was
read, and reading a file that no longer matches fails.

An observation is a statement computed from a dataset by a named query. It enters the
library as a passage, so it is split into claims and tested like any quoted text. Its
attachment names the dataset and the query, so the text can be computed again and checked.
"""

import datetime
import hashlib
import urllib.request
from pathlib import Path

from mech_vivarium import passages, records

HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mech-prototype"}), timeout=120) as response:
        return response.read()


def cache_path(root, dataset: dict) -> Path:
    return Path(root).resolve().parent / "data-cache" / dataset["id"] / f"{dataset['sha256'][:16]}-{dataset['file']}"


def register(root, dataset_id: str, content: bytes, *, name: str, resource: str, url: str, file: str,
             description: str, columns: list[dict], terms: str | None = None) -> tuple[dict, str]:
    """Record a retrieved file. Returns the record and ``"new"``, ``"changed"`` (the source now
    serves different bytes, so this is a new version) or ``"unchanged"``."""
    digest = hashlib.sha256(content).hexdigest()
    existing = records.read(root, "datasets", dataset_id) if records.versions(root, "datasets", dataset_id) else None
    if existing and existing["sha256"] == digest:
        record, status = existing, "unchanged"
    else:
        today = datetime.date.today().isoformat()
        record = records.append(root, "datasets", {
            "id": dataset_id, "name": name, "resource": resource, "url": url, "file": file, "sha256": digest,
            "bytes": len(content), "retrieved": today, "description": description, "columns": columns,
            **({"terms": terms} if terms else {}), "created": today,
        })
        status = "changed" if existing else "new"
    path = cache_path(root, record)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return record, status


def content(root, dataset: dict) -> bytes:
    """The dataset's bytes, from the cache or fetched again. Raises if they do not match the record."""
    path = cache_path(root, dataset)
    data = path.read_bytes() if path.exists() else fetch(dataset["url"])
    if hashlib.sha256(data).hexdigest() != dataset["sha256"]:
        raise ValueError(f"{records.ref(dataset)}: {dataset['url']} no longer serves the bytes that were recorded on "
                         f"{dataset['retrieved']}; register it again to record the new version")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return data


def observe(root, text: str, *, reference: str, title: str, datasets: list[dict], query: dict, context: dict,
            explanation: str, assumptions: list[str] = ()) -> tuple[dict, str]:
    """Store a statement computed from datasets as a passage. ``query`` is what was computed, in
    enough detail to compute it again."""
    return passages.add_passage(
        root, text, {"reference": reference, "title": title},
        {"resource": datasets[0]["resource"], "dataset": [records.ref(d) for d in datasets], "query": query,
         "where": "dataset", "evidence_source": "HUMAN_CLINICAL", "explanation": explanation},
        context, list(assumptions))


def data_assumption(root, assumption_id: str, claim: str, alternative: str, standing: str, context: dict) -> str:
    """A data assumption that observations from a source rest on; written once."""
    if not records.versions(root, "assumptions", assumption_id):
        records.append(root, "assumptions", {
            "id": assumption_id, "claim": claim, "kind": "data", "context": context, "applies_to": [],
            "evidence": {"for": [], "against": []}, "alternative": alternative, "standing": standing,
            "created": datetime.date.today().isoformat(),
        })
    return assumption_id
