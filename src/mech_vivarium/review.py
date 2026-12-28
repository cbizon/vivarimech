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


def _versions_at(repo: Path, ref: str, directory: str) -> list[int]:
    """The version numbers a record directory holds at a commit."""
    done = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", f"{ref}:{directory}"], capture_output=True, text=True)
    names = done.stdout.split() if done.returncode == 0 else []
    return sorted({int(Path(name).stem[1:]) for name in names if name.endswith(".yaml")})


def packet(repo, base: str, head: str = "HEAD", library: str = "library") -> str:
    """What a reviewer is given for the changes between ``base`` and ``head``: records added and model text changed.

    ``base`` is taken at the point the branch left it (the merge base), so later work on the base does not show. A
    record that gained several versions on the branch is shown once, as it ends up, against what the base had.
    """
    repo = Path(repo)
    fork = _git(repo, "merge-base", base, head).strip()
    touched = sorted({line.split("\t", 1)[1] for line in _git(repo, "diff", "--name-status", "--diff-filter=AM", fork, head).splitlines()})
    out = ["# Review packet", "", f"Changes between `{base}` (at {fork[:9]}) and `{head}`. Records and model text only: the log, commit messages "
           "and the pull request's description are left out on purpose. Each record is shown once, as the branch leaves it, against what the "
           "base had.", ""]

    def load(ref, path):
        text = _show(repo, ref, path)
        return yaml.safe_load(text) if text else None

    def changed(kind):
        """(id, version at the base or None, version at the head) for each record of a kind the branch touched."""
        ids = sorted({Path(path).parent.name for path in touched if path.startswith(f"{library}/{kind}/") and path.endswith(".yaml")})
        found = []
        for record_id in ids:
            directory = f"{library}/{kind}/{record_id}"
            before, after = _versions_at(repo, fork, directory), _versions_at(repo, head, directory)
            found.append((record_id, before[-1] if before else None, after[-1]))
        return found

    def section(title, entries):
        if entries:
            out.extend([f"## {title}", "", *entries])

    section("Proposals", [f"### `{p}`\n\n```yaml\n{_show(repo, head, p).strip()}\n```\n" for p in touched if PROPOSALS in p and p.endswith(".yaml")])

    components = changed("components")
    adopted_text = {_show(repo, head, f"{library}/components/{i}/v{after}.ant") for i, before, after in components if before is not None}
    models, records_shown, model_changed = [], [], []
    for record_id, before, after in components:
        directory = f"{library}/components/{record_id}"
        new = load(head, f"{directory}/v{after}.yaml")
        text = _show(repo, head, f"{directory}/v{after}.ant")
        old = load(fork, f"{directory}/v{before}.yaml") if before else None
        if before is None:
            # A new component, usually an alternative written on the branch. If it was adopted its text is the adopted
            # version's, which is shown as a diff; it is not printed again.
            same = text in adopted_text
            records_shown.append(f"### {record_id} v{after} (new" + (f", alternative to {new['alternative_to']}" if new.get("alternative_to") else "") + ")\n\n"
                                 + ("Its model text is the adopted version's, shown above as a diff.\n" if same else "")
                                 + "Description:\n\n> " + new["description"].replace("\n", "\n> ") + "\n")
            if text and not same:
                models.append(f"### `{directory}/v{after}.ant` (new)\n\n```\n{text.strip()}\n```\n")
            continue
        old_text = _show(repo, fork, f"{directory}/v{before}.ant")
        if text != old_text:
            model_changed.append(record_id)
            lines = difflib.unified_diff((old_text or "").splitlines(), (text or "").splitlines(), f"{record_id} v{before}", f"{record_id} v{after}", lineterm="", n=2)
            models.append(f"### {record_id}: v{before} to v{after}\n\n```diff\n" + "\n".join(lines) + "\n```\n")
        was = {p["name"]: p for p in old.get("parameters", [])}
        moved = [p for p in new.get("parameters", []) if was.get(p["name"]) != p]
        gone = sorted(set(was) - {p["name"] for p in new.get("parameters", [])})
        entry = [f"### {record_id}: v{before} to v{after}", "", "Description:", "", "> " + new["description"].replace("\n", "\n> "), ""]
        if moved:
            entry += ["Parameters added or given a new basis:", ""] + [f"- `{p['name']}` ({p.get('units')}): {p.get('basis')}" for p in moved] + [""]
        if gone:
            entry += [f"Parameters removed: {', '.join(gone)}", ""]
        for port in ("inputs", "outputs"):
            had = {p["name"] for p in old.get(port, [])}
            fresh = [p["name"] for p in new.get(port, []) if p["name"] not in had]
            if fresh:
                entry += [f"New {port}: {', '.join(fresh)}", ""]
        records_shown.append("\n".join(entry))
    section("Model text changed", models)
    section("Component records", records_shown)

    tests = []
    for record_id, before, after in changed("regressions"):
        regression = load(head, f"{library}/regressions/{record_id}/v{after}.yaml")
        moved = [t for t in regression.get("tests", []) if t.get("status") not in (None, "unchanged")]
        def side(result):
            if not isinstance(result, dict):
                return str(result)
            value = result.get("ratio") if result.get("ratio") is not None else result.get("value")
            return f"{result.get('outcome')}" + (f" ({value:.3g})" if isinstance(value, (int, float)) else "")
        summary = regression.get("summary") or {}
        counts = ", ".join(f"{summary[key]} {key.replace('_', ' ')}" for key in ("unchanged", "newly_agreeing", "newly_disagreeing") if key in summary)
        tests.append(f"### {record_id}\n\n- {counts}\n" + "".join(
            f"- {t.get('status')}: {t.get('test')} reads {t.get('observable')}, expected {t.get('expected')}: {side(t.get('before'))} -> {side(t.get('after'))}\n" for t in moved))
    section("Tests that changed outcome under each proposal", tests)

    def plain(kind, title, fields):
        entries = []
        for record_id, before, after in changed(kind):
            new, old = load(head, f"{library}/{kind}/{record_id}/v{after}.yaml"), (load(fork, f"{library}/{kind}/{record_id}/v{before}.yaml") if before else None)
            shown = _changed_fields(old, new)
            body = {key: shown[key] for key in fields if key in shown}
            if body:
                entries.append(f"### {record_id} v{after} ({'new' if before is None else f'was v{before}; fields that changed'})\n\n"
                               f"```yaml\n{yaml.safe_dump(body, sort_keys=False, allow_unicode=True, width=120).strip()}\n```\n")
        section(title, entries)

    entries = []
    for record_id, before, after in changed("assumptions"):
        if record_id.startswith("assume-param-"):
            continue
        new = load(head, f"{library}/assumptions/{record_id}/v{after}.yaml")
        entries.append(f"### {record_id} v{after}\n\n- Claim: {new['claim']}\n- If it is wrong: {new['alternative']}\n- Standing: {new['standing']}\n")
    section("Assumptions (parameter assumptions are with their components)", entries)

    def cited(c):
        passage_id, _, version = c["passage"].rpartition("@v")
        passage = load(head, f"{library}/passages/{passage_id}/v{version}.yaml")
        target = c["target"]
        where = f"{target['kind']}/{target['id']}" + (f"#{target['part']}" if target.get("part") else "")
        return where, passage

    citations = []
    new_ids = set()
    for record_id, before, after in changed("citations"):
        c = load(head, f"{library}/citations/{record_id}/v{after}.yaml")
        new_ids.add(record_id)
        where, passage = cited(c)
        citations.append("\n".join([
            f"### {record_id} v{after} ({'new' if before is None else 'changed'}): {c['relation']} {where}", "",
            f"- Source: {passage['source'].get('reference')}  {passage['source'].get('title', '')}", f"- Quote: \"{passage['text']}\"", f"- Says: {c['says']}",
            *[f"- {label}: {c[key]}" for label, key in (("Source value", "source_value"), ("Model value", "model_value"), ("How compared", "comparable"),
                                                         ("Studied in", "organism"), ("Evidence", "evidence_source")) if c.get(key)], ""]))
    section("Citations added or changed on this branch", citations)

    # Citations that were there before and state what the model has: a change to the model text can leave them stale.
    standing = []
    if model_changed:
        done = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", f"{head}:{library}/citations"], capture_output=True, text=True)
        listed = done.stdout.split() if done.returncode == 0 else []  # a library with no citations yet has no such directory
        for record_id in listed:
            if record_id in new_ids:
                continue
            directory = f"{library}/citations/{record_id}"
            c = load(head, f"{directory}/v{_versions_at(repo, head, directory)[-1]}.yaml")
            if c["target"].get("kind") == "components" and c["target"].get("id") in model_changed and c.get("model_value"):
                standing.append(f"- {record_id}: {c['relation']} {c['target'].get('part') or 'the component'} of {c['target']['id']}. Model value as recorded: {c['model_value']}")
    section("Citations already on the components whose model text changed (not touched by this branch; check that what they say of the model still holds)", standing + [""] if standing else [])
    plain("differences", "Differences from the literature", ("target", "kind", "model", "literature", "size", "reconcile", "standing", "explanation"))
    plain("predictions", "Predictions", ("statement", "kind", "runs", "readings", "standing", "rests_on", "literature", "test"))
    return "\n".join(out) + "\n"
