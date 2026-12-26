"""Append-only record stores: one YAML file per record version, kept in Git.

Layout: ``<root>/<kind>/<id>/v<N>.yaml``. A record is never rewritten. Revising one
means writing the next version, so every state of the library is a set of files and
every change is a commit.

Only the fields the system computes over are structured. Assessments (``standing``,
``strength``, ``mapping``) are prose and stay prose.

An assumption's ``coverage``, ``dependents`` and ``explains`` are not stored. They are derived
from test records (see ``assumption_view``), because storing them would mean
rewriting the assumption every time a test ran.
"""

import copy
import functools
from pathlib import Path

import yaml

# kind -> (required fields, optional fields)
FIELDS = {
    "components": (
        {"id", "version", "name", "description", "model", "inputs", "outputs", "parameters", "context", "created"},
        {"evidence", "alternative_to", "differs_by", "source", "adopted_as", "written_by", "written_for",
         "replaced_settings"},
    ),
    # Which components make up a model under test.
    "models": (
        {"id", "version", "name", "components", "created"},
        {"note", "species"},
    ),
    "assumptions": (
        {"id", "version", "claim", "kind", "context", "applies_to", "evidence", "alternative", "standing", "created"},
        {"parameter", "alternative_component", "raised_by"},
    ),
    # A passage is quoted text from a source. A claim is one proposition drawn from a passage.
    # A sentence that says three things is one passage and three claims.
    "passages": (
        {"id", "version", "text", "source", "attachments", "context", "assumptions", "created"},
        {"split"},
    ),
    # A dataset is a file retrieved from a source: where it is, when it was read, and its hash.
    # The file itself is kept outside Git in a cache; the hash pins what was read.
    "datasets": (
        {"id", "version", "name", "resource", "url", "file", "sha256", "bytes", "retrieved", "description", "columns", "created"},
        {"terms"},
    ),
    # A need is one thing the model lacks, with the claims that cannot be tested for lack of it.
    # kind "out_of_scope" holds claims no model of this kind could test.
    "needs": (
        {"id", "version", "name", "kind", "description", "claims", "model", "created"},
        set(),
    ),
    # What each flux of a component is: the process, where it runs from and to, and how it is measured.
    "definitions": (
        {"id", "version", "component", "fluxes", "created"},
        set(),
    ),
    # What something in the library rests on: a passage quoted from a paper, tied to a component (or a parameter,
    # pool or flux of it), an assumption or a decision, with how it bears on it. See literature.py.
    "citations": (
        {"id", "version", "target", "passage", "says", "relation", "evidence_source", "written_by", "created"},
        {"source_value", "model_value", "comparable", "organism", "note"},
    ),
    # Where the model is built differently from what is published: another value, another structure, or
    # something it lacks. Rests on citations that report the difference.
    "differences": (
        {"id", "version", "target", "kind", "model", "literature", "citations", "standing", "written_by", "created"},
        {"size", "reconcile", "explanation", "tests"},
    ),
    # How an alternative component comes out on the model's tests. Computed, and computed again
    # when either side changes; the runs behind it are not stored as tests.
    "comparisons": (
        {"id", "version", "alternative", "base", "covers", "summary", "differs", "not_runnable", "run", "created"},
        set(),
    ),
    "claims": (
        {"id", "version", "statement", "kind", "source", "about", "context", "data", "depth",
         "strength", "assumptions", "created"},
        {"supports", "passage", "span", "superseded_by"},
    ),
    "tests": (
        {"id", "version", "compares", "context", "prediction", "observed", "method", "outcome", "assumptions", "run"},
        {"could_have_disagreed", "uninformative_because", "duplicate_of", "replaced_by", "retired"},
    ),
    "resolutions": (
        {"id", "version", "tests", "decision", "status", "reason", "assumptions", "new_versions", "created"},
        {"regression"},
    ),
    "requests": (
        {"id", "version", "for", "need", "searches", "claims", "rejected", "found", "created"},
        {"passages"},
    ),
    "work": (
        {"id", "version", "item", "fingerprint", "actions", "notes", "llm", "run"},
        {"error"},
    ),
    "changes": (
        {"id", "version", "proposal", "regression", "new_versions", "assumptions", "reconciled", "run"},
        set(),
    ),
    "regressions": (
        {"id", "version", "proposal", "tests", "not_dependent", "summary", "run"},
        {"change", "changes"},  # "change" is the single-change form written before proposals took a list
    ),
}

ASSUMPTION_KINDS = {"data", "bridging", "parameter", "structural"}
CLAIM_KINDS = {"measurement", "derived_result", "assertion"}


class _Dumper(yaml.SafeDumper):
    def ignore_aliases(self, data):  # write repeated values out in full, not as &id anchors
        return True


def _represent_str(dumper, value):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _represent_str)


def record_path(root, kind: str, record_id: str, version: int) -> Path:
    return Path(root) / kind / record_id / f"v{version}.yaml"


def versions(root, kind: str, record_id: str) -> list[int]:
    return sorted(int(path.stem[1:]) for path in (Path(root) / kind / record_id).glob("v*.yaml"))


def write(root, kind: str, record: dict) -> Path:
    """Write one record version. Fails if it exists or would leave a gap."""
    required, optional = FIELDS[kind]
    missing = required - record.keys()
    unknown = record.keys() - required - optional
    if missing or unknown:
        raise ValueError(f"{kind} record {record.get('id')!r}: missing {sorted(missing)}, unknown {sorted(unknown)}")
    if kind == "assumptions" and record["kind"] not in ASSUMPTION_KINDS:
        raise ValueError(f"assumption kind {record['kind']!r} is not one of {sorted(ASSUMPTION_KINDS)}")
    if kind == "claims" and record["kind"] not in CLAIM_KINDS:
        raise ValueError(f"claim kind {record['kind']!r} is not one of {sorted(CLAIM_KINDS)}")
    expected = (versions(root, kind, record["id"]) or [0])[-1] + 1
    if record["version"] != expected:
        raise ValueError(f"{kind} {record['id']}: next version is {expected}, got {record['version']}")
    path = record_path(root, kind, record["id"], record["version"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as handle:  # "x": two writers of the same version cannot both succeed
        yaml.dump(record, handle, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
    return path


def append(root, kind: str, record: dict) -> dict:
    """Write ``record`` as the next version of its id; returns the stored record."""
    version = (versions(root, kind, record["id"]) or [0])[-1] + 1
    record = {"id": record["id"], "version": version, **{k: v for k, v in record.items() if k not in ("id", "version")}}
    write(root, kind, record)
    return record


def read(root, kind: str, record_id: str, version: int | None = None) -> dict:
    if version is None:
        known = versions(root, kind, record_id)
        if not known:
            raise KeyError(f"no {kind} record {record_id!r} in {root}")
        version = known[-1]
    path = record_path(root, kind, record_id, version)
    stat = path.stat()
    return copy.deepcopy(_load(str(path), stat.st_mtime_ns, stat.st_size))


@functools.lru_cache(maxsize=None)
def _load(path: str, modified: int, size: int) -> dict:
    # Records are never rewritten, so a parsed file stays valid; the key still carries the
    # file's time and size in case one is edited by hand.
    # The C parser reads the same YAML several times faster; the library is thousands of files.
    return yaml.load(Path(path).read_text(), Loader=yaml.CSafeLoader)


def latest(root, kind: str, include_superseded: bool = False) -> list[dict]:
    """The latest version of every record of a kind.

    A claim that was superseded (replaced by claims drawn from its passage), the tests of
    such a claim, a test folded into an identical one, and a test replaced by one test
    per claim are history. They are left out
    unless asked for.
    """
    directory = Path(root) / kind
    if not directory.is_dir():
        return []
    found = [read(root, kind, path.name) for path in sorted(directory.iterdir()) if path.is_dir()]
    if include_superseded or kind not in ("claims", "tests"):
        return found
    if kind == "claims":
        return [claim for claim in found if "superseded_by" not in claim]
    superseded = {claim["id"] for claim in latest(root, "claims", include_superseded=True) if "superseded_by" in claim}
    return [test for test in found
            if "duplicate_of" not in test and "replaced_by" not in test and "retired" not in test
            and test["compares"]["claim"].rpartition("@v")[0] not in superseded]


def ref(record: dict) -> str:
    return f"{record['id']}@v{record['version']}"


def read_ref(root, kind: str, reference: str) -> dict:
    record_id, _, version = reference.rpartition("@v")
    return read(root, kind, record_id, int(version))


def assumption_views(root) -> dict[str, dict]:
    """Derived fields of every assumption, in one pass over the library.

    - ``coverage``: tests that invoked the assumption, with the conditions they ran.
    - ``dependents``: claims that carry it, plus tests that invoked it or that
      depend on a component it applies to.
    - ``explains``: resolutions that use it to explain a misfit while leaving the
      model unchanged. An assumption that explains many misfits and has little
      coverage is being used as an escape hatch.
    - ``blamed``: resolutions that name it as the cause of a misfit the model cannot
      yet fix. Each is an argument for writing the alternative.
    Weight is ``len(dependents)`` and attention is ``len(coverage)``. Both are counts
    over the graph, not judgements; the judgement is the record's ``standing``.
    """
    assumptions = latest(root, "assumptions")
    views = {a["id"]: {"coverage": [], "dependents": [], "explains": [], "blamed": []} for a in assumptions}
    by_component: dict[str, list[str]] = {}
    for assumption in assumptions:
        for component_id in assumption["applies_to"]:
            by_component.setdefault(component_id, []).append(assumption["id"])
    for claim in latest(root, "claims"):
        for assumption_id in claim["assumptions"]:
            if assumption_id in views:
                views[assumption_id]["dependents"].append(ref(claim))
    for test in latest(root, "tests"):
        invoked = set(test["assumptions"]) & views.keys()
        through = {a for reference in test["run"]["depends_on"] for a in by_component.get(reference.rpartition("@v")[0], [])}
        for assumption_id in invoked:
            views[assumption_id]["coverage"].append(
                {"test": ref(test), "outcome": test["outcome"], "conditions": test["context"]["conditions"]})
        for assumption_id in sorted(invoked | through):
            views[assumption_id]["dependents"].append(ref(test))
    for resolution in latest(root, "resolutions"):
        key = {"model_unchanged": "explains", "cause_identified": "blamed"}.get(resolution["decision"])
        if key is None or (key == "blamed" and resolution["status"] != "accepted"):
            continue
        for assumption_id in resolution["assumptions"]:
            if assumption_id in views:
                views[assumption_id][key].append(ref(resolution))
    return views


def assumption_view(root, assumption_id: str) -> dict:
    """Derived fields of one assumption; see ``assumption_views``."""
    read(root, "assumptions", assumption_id)  # fail if there is no such assumption
    return assumption_views(root)[assumption_id]
