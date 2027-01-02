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
        {"source_value", "model_value", "comparable", "organism", "note", "read_from", "runs", "readings", "templates"},
    ),
    # Where the model is built differently from what is published: another value, another structure, or
    # something it lacks. Rests on citations that report the difference.
    "differences": (
        {"id", "version", "target", "kind", "model", "literature", "citations", "standing", "written_by", "created"},
        {"size", "reconcile", "explanation", "tests", "read_from", "runs", "readings", "templates"},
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
    # What the model says about something not yet compared with data: the runs that produce it, what is read from
    # them and what it came to when written, what it rests on, and whether anyone has measured it. See predictions.py.
    "predictions": (
        {"id", "version", "statement", "kind", "model", "runs", "readings", "standing", "rests_on", "test", "written_by", "created"},
        {"literature", "citations", "explanation", "note"},
    ),
    # A disease or state by its MONDO term, with the settings that stand for it in a model, or what the model would
    # need before it could be set. See phenotypes.py.
    "conditions": (
        {"id", "version", "name", "mondo", "model", "settable", "settings", "chosen", "written_by", "created"},
        {"run", "xrefs", "needs", "note", "patients"},
    ),
    # An HP term with the reading that shows it and the threshold that counts as having it, or why there is no rule.
    # What each condition shows is worked out from these, not stored. See phenotypes.py.
    "phenotypes": (
        {"id", "version", "hp", "written_by", "created"},
        {"reading", "comparison", "direction", "threshold", "basis", "no_rule", "note", "population", "by_age"},
    ),
    # A finding established for a condition on the strength of a cited source, whatever the HPO annotation file has
    # for it. The comparison counts it as expected, marked as resting on the literature. See phenotypes.py.
    "expectations": (
        {"id", "version", "condition", "hp", "annotation_file", "written_by", "created"},
        {"note"},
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


def read(root, kind: str, record_id: str, version: int | None = None, as_stored: bool = False) -> dict:
    """One record. The latest version of a test comes with its result under the components as they now are
    (see ``current``), unless ``as_stored``."""
    known = versions(root, kind, record_id) if version is None or kind == "tests" else None
    if version is None:
        if not known:
            raise KeyError(f"no {kind} record {record_id!r} in {root}")
        version = known[-1]
    path = record_path(root, kind, record_id, version)
    stat = path.stat()
    record = copy.deepcopy(_load(str(path), stat.st_mtime_ns, stat.st_size))
    if kind == "tests" and not as_stored and version == known[-1]:
        return current(root, record)
    return record


# --- the result of a test under the model as it now is --------------------------
#
# A test record holds what the test is (its claim, what is simulated, how it is compared) and the result it gave when
# it was written, against the component versions of that day. When a component changes, the test does not: only its
# result does. That result is derived. It is kept in one file per test under ``.results``, which is rewritten each
# time and is not part of the record store or of version control: anyone can recompute it from the records, and two
# branches that change the model never have to merge it.

RESULTS = ".results"


class StaleResult(RuntimeError):
    """A test's result has not been derived for the components as they now are."""


def result_path(root, test_id: str) -> Path:
    return Path(root) / RESULTS / "tests" / f"{test_id}.yaml"


def _component_state(root) -> tuple[dict, frozenset]:
    """The latest reference of every component, and the alternatives that are finished with."""
    directory = Path(root) / "components"
    stamp = tuple(sorted((entry.name, entry.stat().st_mtime_ns) for entry in directory.iterdir() if entry.is_dir()))
    return _component_state_at(str(root), stamp)


@functools.lru_cache(maxsize=8)
def _component_state_at(root: str, stamp: tuple) -> tuple[dict, frozenset]:
    # A directory with no version yet is a component being written: its model file goes in before its record.
    components = [read(root, "components", name) for name, _ in stamp if versions(root, "components", name)]
    # An alternative that was adopted or rejected is finished with. Marking it so writes a new version of it, which
    # must not make the runs against it look out of date.
    return ({component["id"]: ref(component) for component in components},
            frozenset(component["id"] for component in components if component.get("adopted_as")))


def up_to_date(root, references: list[str]) -> bool:
    """Whether every component a result depends on is still at the version it was computed with."""
    newest, finished = _component_state(root)
    return all(newest[reference.rpartition("@v")[0]] == reference or reference.rpartition("@v")[0] in finished
               for reference in references)


def is_history(root, test: dict) -> bool:
    """A test folded into another, replaced or retired, or of a claim that was superseded. Its stored result is kept
    as it was: it is not part of what the model is judged on now."""
    if any(key in test for key in ("duplicate_of", "replaced_by", "retired")):
        return True
    claim_id = test["compares"]["claim"].rpartition("@v")[0]
    path = record_path(root, "claims", claim_id, versions(root, "claims", claim_id)[-1])
    stat = path.stat()
    return "superseded_by" in _load(str(path), stat.st_mtime_ns, stat.st_size)


def derived_result(root, test: dict) -> dict | None:
    """The stored derived result of a test, if it is for this version of the test and for the components as they are."""
    path = result_path(root, test["id"])
    if not path.exists():
        return None
    stat = path.stat()
    result = _load(str(path), stat.st_mtime_ns, stat.st_size)
    if result["test"] != ref(test) or not up_to_date(root, result["run"]["depends_on"]):
        return None
    return copy.deepcopy(result)


def current(root, test: dict) -> dict:
    """A test with its result under the components as they now are.

    The stored result stands while nothing it depends on has changed. After that the derived result is used, and if
    there is none this fails: a result from an older model must never be read as the present one. ``mech reconcile``
    derives whatever is missing.
    """
    if up_to_date(root, test["run"]["depends_on"]) or is_history(root, test):
        return test
    result = derived_result(root, test)
    if result is None:
        raise StaleResult(f"{ref(test)} has no result for the components as they now are; run: mech reconcile")
    return {**test, "prediction": result["prediction"], "outcome": result["outcome"], "run": result["run"],
            "compares": {**test["compares"], "model": result["run"]["inputs"]["components"]}}


def write_result(root, test: dict, prediction, outcome: str, run: dict) -> None:
    """Keep the result of a test under the present components, in place of the one kept before."""
    path = result_path(root, test["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(".writing")
    with scratch.open("w") as handle:
        yaml.dump({"test": ref(test), "prediction": prediction, "outcome": outcome, "run": run}, handle,
                  Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)
    scratch.replace(path)


@functools.lru_cache(maxsize=None)
def _load(path: str, modified: int, size: int) -> dict:
    # Records are never rewritten, so a parsed file stays valid; the key still carries the
    # file's time and size in case one is edited by hand.
    # The C parser reads the same YAML several times faster; the library is thousands of files.
    return yaml.load(Path(path).read_text(), Loader=yaml.CSafeLoader)


def latest(root, kind: str, include_superseded: bool = False, as_stored: bool = False) -> list[dict]:
    """The latest version of every record of a kind.

    A claim that was superseded (replaced by claims drawn from its passage), the tests of
    such a claim, a test folded into an identical one, and a test replaced by one test
    per claim are history. They are left out
    unless asked for.
    """
    directory = Path(root) / kind
    if not directory.is_dir():
        return []
    found = [read(root, kind, path.name, as_stored=as_stored) for path in sorted(directory.iterdir()) if path.is_dir()]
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


def read_ref(root, kind: str, reference: str, as_stored: bool = False) -> dict:
    record_id, _, version = reference.rpartition("@v")
    return read(root, kind, record_id, int(version), as_stored=as_stored)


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
