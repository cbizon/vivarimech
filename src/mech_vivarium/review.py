"""What a pull request changes, put in front of a check and of a reviewer.

Two things are built here, both read-only.

``outcomes`` is every live test with its result under the components as they are. Taken on the base branch and on the
pull request's branch, the two are compared by ``outcome_diff``: which tests changed outcome, which appeared, which
went. That is the regression of a pull request as a whole, whatever proposals it holds.

``packet`` is what a reviewer is given: the records a pull request adds and the model text it changes, with the
sources they cite. It leaves out the builder's account of the work (the log, commit messages, the pull request's
description), so that the reviewer checks the change against its sources and not against the builder's reasoning.
"""

import difflib
import subprocess
from pathlib import Path

import yaml

from mech_vivarium import records

# What a reviewer is shown, by where it lives. Everything else in a pull request is the builder's account or code.
REVIEWED = ("library/components/", "library/assumptions/", "library/citations/", "library/differences/", "library/predictions/",
            "library/changes/", "library/definitions/", "library/models/")
PROPOSALS = "/proposals/"


def outcomes(root) -> dict:
    """Every live test: its outcome and what was read, under the components as they are now."""
    out = {}
    for test in records.latest(root, "tests"):
        if records.is_history(root, test):
            continue
        prediction = test.get("prediction") or {}
        out[test["id"]] = {"outcome": test["outcome"], "claim": test["compares"]["claim"], "observable": prediction.get("observable"),
                           "healthy": prediction.get("healthy"), "perturbed": prediction.get("perturbed"), "ratio": prediction.get("ratio")}
    return out


def _value(entry: dict) -> str:
    ratio, perturbed = entry.get("ratio"), entry.get("perturbed")
    shown = ratio if ratio is not None else perturbed
    return "no value" if shown is None else f"{shown:.3g}"


def outcome_diff(base: dict, head: dict) -> dict:
    """How the tests of a pull request's branch differ from its base's."""
    def agrees(entry): return entry["outcome"] == "agrees"
    both = sorted(set(base) & set(head))
    changed = [{"test": t, "observable": head[t]["observable"], "before": base[t]["outcome"], "after": head[t]["outcome"],
                "value_before": _value(base[t]), "value_after": _value(head[t])} for t in both if base[t]["outcome"] != head[t]["outcome"]]
    return {"newly_agreeing": [c for c in changed if c["after"] == "agrees"],
            "newly_disagreeing": [c for c in changed if c["before"] == "agrees"],
            "other_changes": [c for c in changed if c["after"] != "agrees" and c["before"] != "agrees"],
            "added": sorted(set(head) - set(base)), "removed": sorted(set(base) - set(head)),
            "counts": {"base": {"tests": len(base), "agree": sum(map(agrees, base.values()))},
                       "head": {"tests": len(head), "agree": sum(map(agrees, head.values()))}}}


def diff_markdown(diff: dict, head: dict) -> str:
    counts = diff["counts"]
    lines = ["## Tests: this branch against its base", "",
             f"- Base: {counts['base']['agree']} of {counts['base']['tests']} live tests agree.",
             f"- This branch: {counts['head']['agree']} of {counts['head']['tests']} agree.",
             f"- Newly agreeing: {len(diff['newly_agreeing'])}. Newly disagreeing: {len(diff['newly_disagreeing'])}. "
             f"Tests added: {len(diff['added'])}. Tests removed: {len(diff['removed'])}.", ""]
    for title, key in (("Newly disagreeing", "newly_disagreeing"), ("Newly agreeing", "newly_agreeing"), ("Other changes of outcome", "other_changes")):
        if diff[key]:
            lines += [f"### {title}", "", "| Test | Reads | Before | After |", "|---|---|---|---|"]
            lines += [f"| {c['test']} | {c['observable']} | {c['before']} ({c['value_before']}) | {c['after']} ({c['value_after']}) |" for c in diff[key]]
            lines.append("")
    if diff["added"]:
        lines += ["### Tests added", ""] + [f"- {t}: {head[t]['outcome']}, {head[t]['observable']} {_value(head[t])}" for t in diff["added"][:200]] + [""]
    if diff["removed"]:
        lines += ["### Tests removed", ""] + [f"- {t}" for t in diff["removed"][:200]] + [""]
    return "\n".join(lines)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _show(repo: Path, ref: str, path: str) -> str | None:
    done = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def _previous(path: str) -> str | None:
    """The path of the version before this one, for ``.../v7.yaml`` or ``.../v7.ant``."""
    file = Path(path)
    number = int(file.stem[1:])
    return str(file.with_name(f"v{number - 1}{file.suffix}")) if number > 1 else None


def _changed_fields(old: dict | None, new: dict, skip=("version", "created", "run")) -> dict:
    return {key: value for key, value in new.items() if key not in skip and (old is None or old.get(key) != value)}


def packet(repo, base: str, head: str = "HEAD", library: str = "library") -> str:
    """What a reviewer is given for the changes between ``base`` and ``head``: records added and model text changed.

    ``base`` is taken at the point the branch left it (the merge base), so later work on the base does not show.
    """
    repo = Path(repo)
    fork = _git(repo, "merge-base", base, head).strip()
    added = [line.split("\t", 1) for line in _git(repo, "diff", "--name-status", "--diff-filter=AM", fork, head).splitlines()]
    paths = sorted(path for _, path in added)
    out = ["# Review packet", "", f"Changes between `{base}` (at {fork[:9]}) and `{head}`. Records and model text only: the log, commit messages "
           "and the pull request's description are left out on purpose.", ""]

    def read(path):
        return yaml.safe_load(_show(repo, head, path))

    def section(title, entries):
        if entries:
            out.extend([f"## {title}", "", *entries])

    proposals = [f"### `{p}`\n\n```yaml\n{_show(repo, head, p).strip()}\n```\n" for p in paths if PROPOSALS in p and p.endswith(".yaml")]
    section("Proposals", proposals)

    models = []
    for path in (p for p in paths if p.startswith(f"{library}/components/") and p.endswith(".ant")):
        before = _show(repo, fork, _previous(path)) if _previous(path) else None
        if before is None:  # the first version of an alternative: show it against what it is an alternative to, if anything
            models.append(f"### `{path}` (new)\n\n```\n{_show(repo, head, path).strip()}\n```\n")
            continue
        lines = difflib.unified_diff(before.splitlines(), _show(repo, head, path).splitlines(), _previous(path), path, lineterm="", n=2)
        models.append(f"### `{path}`\n\n```diff\n" + "\n".join(lines) + "\n```\n")
    section("Model text changed", models)

    components = []
    for path in (p for p in paths if p.startswith(f"{library}/components/") and p.endswith(".yaml")):
        new = read(path)
        old_text = _show(repo, fork, _previous(path)) if _previous(path) else None
        old = yaml.safe_load(old_text) if old_text else None
        was = {p["name"]: p for p in (old or {}).get("parameters", [])}
        moved = [p for p in new.get("parameters", []) if was.get(p["name"]) != p]
        entry = [f"### {new['id']} v{new['version']}", "", "Description:", "", "> " + new["description"].replace("\n", "\n> "), ""]
        if moved:
            entry += ["Parameters added or given a new basis:", ""] + [f"- `{p['name']}` ({p.get('units')}): {p.get('basis')}" for p in moved] + [""]
        for port in ("inputs", "outputs"):
            had = {p["name"] for p in (old or {}).get(port, [])}
            fresh = [p["name"] for p in new.get(port, []) if p["name"] not in had]
            if fresh and old is not None:
                entry += [f"New {port}: {', '.join(fresh)}", ""]
        components.append("\n".join(entry))
    section("Component records", components)

    def plain(prefix, title, fields):
        entries = []
        for path in (p for p in paths if p.startswith(f"{library}/{prefix}/")):
            new = read(path)
            old_text = _show(repo, fork, _previous(path)) if _previous(path) else None
            shown = _changed_fields(yaml.safe_load(old_text) if old_text else None, new)
            body = {key: shown[key] for key in fields if key in shown}
            if body:
                entries.append(f"### {new['id']} v{new['version']}\n\n```yaml\n{yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=120).strip()}\n```\n")
        section(title, entries)

    structural = [p for p in paths if p.startswith(f"{library}/assumptions/") and "/assume-param-" not in p]
    entries = []
    for path in structural:
        new = read(path)
        entries.append(f"### {new['id']} v{new['version']}\n\n- Claim: {new['claim']}\n- If it is wrong: {new['alternative']}\n- Standing: {new['standing']}\n")
    section("Assumptions (parameter assumptions are with their components)", entries)

    citations = []
    for path in (p for p in paths if p.startswith(f"{library}/citations/")):
        c = read(path)
        passage_id, _, version = c["passage"].rpartition("@v")
        passage = yaml.safe_load(_show(repo, head, f"{library}/passages/{passage_id}/v{version}.yaml"))
        target = c["target"]
        where = f"{target['kind']}/{target['id']}" + (f"#{target['part']}" if target.get("part") else "")
        citations.append("\n".join([
            f"### {c['id']}: {c['relation']} {where}", "", f"- Source: {passage['source'].get('reference')}  {passage['source'].get('title', '')}",
            f"- Quote: \"{passage['text']}\"", f"- Says: {c['says']}",
            *[f"- {label}: {c[key]}" for label, key in (("Source value", "source_value"), ("Model value", "model_value"), ("How compared", "comparable"),
                                                         ("Studied in", "organism"), ("Evidence", "evidence_source")) if c.get(key)], ""]))
    section("Citations", citations)
    plain("differences", "Differences from the literature", ("target", "kind", "model", "literature", "size", "reconcile", "standing", "explanation"))
    plain("predictions", "Predictions", ("statement", "kind", "runs", "readings", "standing", "rests_on", "literature", "test"))
    plain("changes", "Adoptions recorded", ("proposal", "new_versions", "regression"))
    return "\n".join(out) + "\n"
