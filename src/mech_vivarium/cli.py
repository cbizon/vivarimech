"""Command line for the record library: import, test, replay, regress, resolve."""

import argparse
import datetime
from pathlib import Path

import yaml

from mech_vivarium import composite, records
from mech_vivarium.dismech_import import import_evidence
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import conflicts, resolve
from mech_vivarium.runner import replay, run_test


def parameter_assumptions(root, component_id: str) -> list[str]:
    """One parameter assumption per fixed parameter of a component, read from its model."""
    component = records.read(root, "components", component_id)
    written = []
    for parameter in component["parameters"]:
        assumption_id = f"assume-param-{component_id}-{parameter['name'].replace('_', '-').lower()}"
        if records.versions(root, "assumptions", assumption_id):
            continue
        value = composite.parameter_value(root, component, parameter["name"])
        records.append(root, "assumptions", {
            "id": assumption_id,
            "claim": f"{parameter['name']} in {component['name'].lower()} is about {value:g} {parameter['units']}, "
                     "and is a constant.",
            "kind": "parameter",
            "context": component["context"],
            "applies_to": [component_id],
            "evidence": {"for": [], "against": []},
            "alternative": "None stated.",
            "standing": f"Unexamined. {parameter['basis']}",
            "parameter": {"component": component_id, "name": parameter["name"], "value": value,
                          "units": parameter["units"]},
            "created": datetime.date.today().isoformat(),
        })
        written.append(assumption_id)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mech", description=__doc__)
    parser.add_argument("--library", default="library", help="record store root (default: ./library)")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("import-dismech", help="import evidence blocks from a DisMech disorder YAML as claims")
    cmd.add_argument("source", type=Path)
    cmd.add_argument("--commit", required=True, help="dismech commit the file was copied from")
    cmd.add_argument("--select", nargs="+", required=True, help="YAML path prefixes, e.g. biochemical/0")
    cmd.add_argument("--species-id", default="NCBITaxon:9606")
    cmd.add_argument("--species-label", default="Homo sapiens")

    cmd = commands.add_parser("parameter-assumptions", help="write a parameter assumption per fixed parameter")
    cmd.add_argument("component")

    cmd = commands.add_parser("test", help="run test specs and record the results")
    cmd.add_argument("specs", nargs="+", type=Path)

    cmd = commands.add_parser("replay", help="re-run stored tests from their stored inputs")
    cmd.add_argument("tests", nargs="*", help="test ids (default: all)")

    cmd = commands.add_parser("regress", help="re-run dependent stored tests under a proposed parameter change")
    cmd.add_argument("proposal", type=Path)

    cmd = commands.add_parser("resolve", help="record what was decided about one or more tests")
    cmd.add_argument("resolution", type=Path)

    commands.add_parser("conflicts", help="list disagreeing tests and the resolutions that name them")

    commands.add_parser("assumptions", help="list assumptions with derived weight and attention")

    args = parser.parse_args(argv)
    root = args.library

    if args.command == "import-dismech":
        written = import_evidence(args.source, args.commit, root,
                                  {"id": args.species_id, "label": args.species_label}, args.select)
        for kind, ids in written.items():
            print(f"{kind}: {len(ids)}")
            for record_id in ids:
                print(f"  {record_id}")
    elif args.command == "parameter-assumptions":
        for assumption_id in parameter_assumptions(root, args.component):
            print(assumption_id)
    elif args.command == "test":
        for path in args.specs:
            test = run_test(root, yaml.safe_load(path.read_text()))
            ratio = f"{test['prediction']['ratio']:.3f}x" if test["prediction"] else "-"
            print(f"{records.ref(test)}  {test['outcome']:22s} {ratio:>9s}  {path.name}")
    elif args.command == "replay":
        tests = [records.read(root, "tests", t) for t in args.tests] or records.latest(root, "tests")
        for test in tests:
            result = replay(root, test)
            print(f"{records.ref(test)}  stored {test['outcome']}, now {result['outcome']}"
                  f"{'' if result['reproduces'] else '  DOES NOT REPRODUCE'}")
        if not all(replay(root, test)["reproduces"] for test in tests):
            raise SystemExit(1)
    elif args.command == "regress":
        report = regress(root, yaml.safe_load(args.proposal.read_text()))
        change = report["change"]
        print(f"{records.ref(report)}: {change['parameter']} {change['from']:g} -> {change['to']:g} in {change['component']}")
        for entry in report["tests"]:
            print(f"  {entry['status']:18s} {entry['test']}  {entry['observable']} expected {entry['expected']}: "
                  f"{entry['before']['ratio']:.3f}x -> {entry['after']['ratio']:.3f}x")
        print(f"  {report['summary']}; {len(report['not_dependent'])} stored tests do not depend on the change")
    elif args.command == "resolve":
        resolution = resolve(root, yaml.safe_load(args.resolution.read_text()))
        print(f"{records.ref(resolution)}  {resolution['status']} {resolution['decision']}  {resolution['tests']}")
    elif args.command == "conflicts":
        for conflict in conflicts(root):
            print(f"{'open    ' if conflict['open'] else 'resolved'} {conflict['test']}  {conflict['claim']}")
            for entry in conflict["resolutions"]:
                print(f"           {entry['status']:9s} {entry['decision']:15s} {entry['resolution']}")
    elif args.command == "assumptions":
        rows = []
        for assumption in records.latest(root, "assumptions"):
            view = records.assumption_view(root, assumption["id"])
            rows.append((len(view["dependents"]), len(view["coverage"]), len(view["explains"]),
                         assumption["kind"], assumption["id"]))
        print("weight attention explains kind        id")
        for weight, attention, explains, kind, assumption_id in sorted(rows, reverse=True):
            print(f"{weight:6d} {attention:9d} {explains:8d} {kind:11s} {assumption_id}")
