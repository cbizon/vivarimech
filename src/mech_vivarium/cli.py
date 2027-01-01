"""Command line for the record library: import, test, replay, regress, resolve."""

import argparse
from pathlib import Path

import yaml

from mech_vivarium import compare, biomodels_import, llm, migrate, records, site, worker
from mech_vivarium.changes import accept, reconcile, stale_tests, sync_parameter_assumptions
from mech_vivarium.dismech_import import fetch_disorder, import_evidence
from mech_vivarium.queue import queue, state_markdown
from mech_vivarium.regression import regress
from mech_vivarium.resolutions import conflicts, resolve
from mech_vivarium.runner import execute_many, fold_duplicates, refine_coupling, run_test


def print_report(report: dict):
    print(records.ref(report))
    for change in report["changes"]:
        if "replace" in change:
            print(f"  replace {change['replace']} with {change['with']}")
        else:
            print(f"  {change['parameter']} {change['from']:g} -> {change['to']:g} in {change['component']}")
    for entry in report["tests"]:
        def shown(side):  # a direction against a reference value of zero has no ratio
            value = side.get("value", side["ratio"])
            return "no ratio" if value is None else f"{value:.3g}"
        print(f"  {entry['status']:18s} {entry['test']}  {entry['observable']} expected {entry['expected']}: "
              f"{shown(entry['before'])} -> {shown(entry['after'])}")
    print(f"  {report['summary']}; {len(report['not_dependent'])} stored tests do not depend on the change")
    if "of_the_model" in report["summary"]:
        print(f"  of which tests of the model itself: {report['summary']['of_the_model']}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mech", description=__doc__)
    parser.add_argument("--library", default="library", help="record store root (default: ./library)")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("import-dismech", help="import evidence blocks from a DisMech disorder YAML as claims")
    cmd.add_argument("source", type=Path, help="disorder YAML; with --fetch-to, a disorder name such as Menkes_Disease")
    cmd.add_argument("--commit", required=True, help="dismech commit the file is from")
    cmd.add_argument("--fetch-to", type=Path, help="download the disorder at that commit into this directory")
    cmd.add_argument("--model", help="the models record these passages are gathered for")
    cmd.add_argument("--select", nargs="+", required=True, help="YAML path prefixes, e.g. biochemical/0")
    cmd.add_argument("--species-id", default="NCBITaxon:9606")
    cmd.add_argument("--species-label", default="Homo sapiens")

    cmd = commands.add_parser("search-biomodels", help="search BioModels for models")
    cmd.add_argument("query")

    cmd = commands.add_parser("import-biomodels", help="import a BioModels entry as a component and claims")
    cmd.add_argument("model_id", help="e.g. BIOMD0000000613")
    cmd.add_argument("--file", type=Path, help="SBML file already on disk; without it the entry is downloaded")
    cmd.add_argument("--download-to", type=Path, help="directory for the downloaded file")
    cmd.add_argument("--claims", nargs="*", default=["reactions"], choices=["reactions", "parameters"])
    cmd.add_argument("--model", help="the models record the model's claims are gathered for")
    cmd.add_argument("--species-id", default="NCBITaxon:9606")
    cmd.add_argument("--species-label", default="Homo sapiens")

    cmd = commands.add_parser("new-model", help="record which components make up a model under test")
    cmd.add_argument("model_id")
    cmd.add_argument("--name", required=True)
    cmd.add_argument("--components", nargs="+", required=True)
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

    cmd = commands.add_parser("accept", help="regress a proposal, write the new versions, re-run stale tests")
    cmd.add_argument("proposal", type=Path)

    for name, text in (("add-component", "check a component written by hand and add it to a model"),
                       ("add-alternative", "check an alternative to a component, written by hand, and record it")):
        cmd = commands.add_parser(name, help=text)
        cmd.add_argument("proposal", type=Path)
        cmd.add_argument("--model", required=True)
    cmd = commands.add_parser("import-trial", help="record ClinicalTrials.gov posted results as a dataset and passages")
    cmd.add_argument("nct", nargs="+")
    cmd.add_argument("--model")
    cmd = commands.add_parser("import-trials-for", help="import every registered trial with posted results on a condition, if not already in")
    cmd.add_argument("condition")
    cmd.add_argument("--model")
    cmd.add_argument("--limit", type=int, default=20)
    cmd = commands.add_parser("import-nhanes", help="record NHANES files as datasets and summary observations as passages")
    cmd.add_argument("--model")
    cmd = commands.add_parser("import-hpo", help="record one release of the Human Phenotype Ontology as datasets: its disease annotations and its terms")
    cmd.add_argument("--release", required=True, help="the release's name, as v2026-12-09")
    cmd = commands.add_parser("remap-germline", help="re-run tests of inherited defects with the body-wide gene dial")
    cmd.add_argument("--model", required=True)
    cmd = commands.add_parser("sort-needs", help="sort untestable claims into needs by rules written by hand")
    cmd.add_argument("rules", type=Path)
    cmd.add_argument("--model", required=True)
    cmd.add_argument("--dry-run", action="store_true", help="show what would be sorted and write nothing")
    cmd = commands.add_parser("decide-by-hand", help="apply a person's decisions about claims: test specs, or why a claim cannot be tested")
    cmd.add_argument("decisions", type=Path)
    cmd = commands.add_parser("define-fluxes", help="record what each flux of a model's components is, and make each readable")
    cmd.add_argument("definitions", type=Path)
    cmd = commands.add_parser("lit", help="read the literature: search PubMed, or print a paper's abstract, full text or tables")
    cmd.add_argument("action", choices=["search", "read", "tables", "add", "add-bib"])
    cmd.add_argument("what", help="a PubMed query, a PMID, or for add-bib a BibTeX file")
    cmd.add_argument("--papers", type=Path, help="add-bib: the folder that holds the PDFs, searched with its subfolders")
    cmd.add_argument("--file", type=Path, help="add: the paper's full text as a PDF or plain text file")
    cmd.add_argument("--sure", action="store_true", help="add: keep the file although its text does not show the paper's title")
    cmd.add_argument("--limit", type=int, default=10, help="search: how many papers")
    cmd.add_argument("--full", action="store_true", help="read: the open full text from PubMed Central, not the abstract")
    cmd.add_argument("--grep", help="read --full: only lines matching this regular expression, case ignored")
    cmd.add_argument("--around", type=int, default=0, help="read --full --grep: lines of context either side")
    cmd.add_argument("--table", help="tables: only the table with this label, as 'Table 2'")
    cmd.add_argument("--quotes", action="store_true", help="tables: under each row, the text to give as the quote of a citation that rests on it")
    cmd.add_argument("--lines", type=int, help="tables, for a paper added from a PDF: how many lines to show after each caption")
    cmd = commands.add_parser("cite", help="record citations and differences from a findings file, checking each quote against its paper")
    cmd.add_argument("findings", type=Path)
    cmd.add_argument("--by", default="hand", choices=["hand", "worker", "reader"], help="who found them: a person, the worker, or a literature reader")
    cmd.add_argument("--check", action="store_true", help="only say what would be turned away; write nothing")
    cmd = commands.add_parser("predict", help="record predictions of a model from a file, working out each reading now")
    cmd.add_argument("predictions", type=Path)
    cmd.add_argument("--by", default="hand", choices=["hand", "worker", "reader"])
    cmd = commands.add_parser("predictions", help="list a model's predictions; with --check, work each out again and say which have moved")
    cmd.add_argument("--model", required=True)
    cmd.add_argument("--check", action="store_true", help="work each reading out again under the model as it is now")
    cmd = commands.add_parser("import-mondo", help="record MONDO's exact matches to OMIM and Orphanet at one release as datasets: what a condition's MONDO term is checked against")
    cmd.add_argument("--release", required=True, help="the release tag, as v2026-12-01")
    cmd = commands.add_parser("phenotype", help="record conditions, phenotype rules, expectations and the citations they rest on from a file")
    cmd.add_argument("file", type=Path)
    cmd.add_argument("--by", default="hand", choices=["hand", "worker", "reader"])
    cmd = commands.add_parser("phenotypes", help="run each condition of a model and set the phenotype terms it shows against those its disease is annotated with")
    cmd.add_argument("--model", required=True)
    cmd.add_argument("--condition", help="only this condition")
    cmd.add_argument("--check", action="store_true", help="exit 1 if a condition, rule or expectation has no source, a term or disease id is not in the recorded release, a rule reads what no component writes, a term is shown in health, or the groups do not add up")
    cmd.add_argument("--markdown", action="store_true", help="print the comparison as a markdown table with the terms of each group under it")
    cmd = commands.add_parser("outcomes", help="write every live test's outcome under the components as they are, as JSON")
    cmd.add_argument("--out", type=Path, required=True)
    cmd = commands.add_parser("outcome-diff", help="compare two outcome files: which tests changed outcome between a base and a branch")
    cmd.add_argument("base", type=Path)
    cmd.add_argument("head", type=Path)
    cmd.add_argument("--out", type=Path, help="write the comparison as markdown here as well as printing it")
    cmd.add_argument("--fail-on-removed", action="store_true", help="exit 1 if a test of the base is gone from the branch")
    cmd = commands.add_parser("review-packet", help="write what a reviewer is given for a branch: records added and model text changed, without the builder's account")
    cmd.add_argument("--base", default="origin/main")
    cmd.add_argument("--head", default="HEAD")
    cmd.add_argument("--out", type=Path, required=True)
    cmd = commands.add_parser("amend", help="correct what records say (descriptions, parameter bases, assumptions) without changing any model")
    cmd.add_argument("amendment", type=Path)
    cmd = commands.add_parser("readings", help="work out again every number that predictions, citations and differences say the model gives, and list those that moved")
    cmd.add_argument("--model", required=True)
    cmd.add_argument("--check", action="store_true", help="exit 1 if any reading has moved, so a model change cannot go in with records that quote its old numbers")
    cmd.add_argument("--all", action="store_true", help="list every reading, not only those that moved")
    cmd.add_argument("--restate", action="store_true", help="write the next version of every citation and difference whose readings moved, where its sentences are templates")
    cmd = commands.add_parser("sourcing", help="how much of a model's components rests on a cited source")
    cmd.add_argument("--model", required=True)
    cmd = commands.add_parser("name-proteins", help="record which proteins carry out the fluxes of components; describes the model, does not change it")
    cmd.add_argument("proteins", type=Path)
    commands.add_parser("compare", help="compare each undecided alternative with the model, where that is out of date")
    commands.add_parser("retire-alternative-runs", help="one-off: retire stored test runs against alternatives; comparisons replace them")
    commands.add_parser("reconcile", help="re-run tests pinned to component versions that were replaced")
    cmd = commands.add_parser("work", help="take items from the top of the queue and do them")
    cmd.add_argument("--model", nargs="+", required=True,
                     help="the id of a models record, or the component ids that make up the model under test")
    cmd.add_argument("--items", type=int, default=1)
    cmd.add_argument("--max-usd", type=float, help="stop once LLM spending reaches this")
    cmd.add_argument("--commit", action="store_true", help="commit the library after each item (never on main)")
    cmd.add_argument("--kind", nargs="+", choices=["conflict", "structure", "assumption", "alternative", "passage", "claim", "gap", "widen", "hypothesis", "sort", "need"],
                     help="only take items of these kinds")
    cmd.add_argument("--need", nargs="+", help="only re-ask the claims waiting on these needs (use with --kind gap)")
    cmd.add_argument("--parallel", type=int, default=8,
                     help="how many claims or passages to ask about at once (default 8); other kinds go one at a time")
    cmd.add_argument("--ask-model", help="the model to put the worker's questions to (default: the worker's own choice)")
    cmd.add_argument("--retry-declined", action="store_true",
                     help="take up items that a model's safeguards declined before; use with --ask-model to ask another model")
    cmd.add_argument("--target", nargs="+", help="only take items with these targets, as refs (passage-...@v1)")

    cmd = commands.add_parser("site", help="build the library browser: one HTML file, with superseded versions in a folder beside it")
    cmd.add_argument("--out", type=Path, default=Path("site/index.html"))
    cmd.add_argument("--model", help="the models record whose modules are in front (default: the library's first)")

    commands.add_parser("migrate-passages", help="one-off: turn whole-quote claims into passages and atomic claims")

    commands.add_parser("refine-coupling", help="re-run tests whose components exchanged values too rarely")
    commands.add_parser("fold-duplicates", help="fold stored tests that are the same deterministic test into one")

    commands.add_parser("review-tests", help="check each test checks one claim; split the ones that check several")

    commands.add_parser("queue", help="list open work, ranked")
    commands.add_parser("state", help="print the current-state view as markdown")

    cmd = commands.add_parser("resolve", help="record what was decided about one or more tests")
    cmd.add_argument("resolution", type=Path)

    commands.add_parser("conflicts", help="list disagreeing tests and the resolutions that name them")

    commands.add_parser("assumptions", help="list assumptions with derived weight and attention")

    args = parser.parse_args(argv)
    root = args.library

    if args.command == "import-dismech":
        source = fetch_disorder(str(args.source), args.commit, args.fetch_to) if args.fetch_to else args.source
        written = import_evidence(source, args.commit, root,
                                  {"id": args.species_id, "label": args.species_label}, args.select, args.model)
        for kind, ids in written.items():
            print(f"{kind}: {len(ids)}")
            for record_id in ids:
                print(f"  {record_id}")
    elif args.command == "search-biomodels":
        found = biomodels_import.search(args.query)
        print(f"{found['matches']} matches")
        for model in found["models"]:
            print(f"  {model['id']}  {model['format']}  {model['name']}")
    elif args.command == "import-biomodels":
        if args.file is None and args.download_to is None:
            parser.error("give --file, or --download-to to fetch the entry")
        sbml = args.file or biomodels_import.fetch(args.model_id, args.download_to)
        written = biomodels_import.import_model(sbml, args.model_id, root,
                                                {"id": args.species_id, "label": args.species_label}, args.claims,
                                                getattr(args, "model", None))
        for kind, ids in written.items():
            print(f"{kind}: {len(ids)}")
    elif args.command == "new-model":
        for component_id in args.components:
            records.read(root, "components", component_id)
        import datetime
        model = records.append(root, "models", {"id": args.model_id, "name": args.name, "components": args.components,
                                                "species": {"id": args.species_id, "label": args.species_label},
                                                "created": datetime.date.today().isoformat()})
        print(records.ref(model))
    elif args.command == "parameter-assumptions":
        for reference in sync_parameter_assumptions(root, args.component):
            print(reference)
    elif args.command == "test":
        for path in args.specs:
            test = run_test(root, yaml.safe_load(path.read_text()))
            ratio = f"{test['prediction']['ratio']:.3f}x" if test["prediction"] else "-"
            print(f"{records.ref(test)}  {test['outcome']:22s} {ratio:>9s}  {path.name}")
    elif args.command == "replay":
        tests = [records.read(root, "tests", t) for t in args.tests] or records.latest(root, "tests")
        results = execute_many(root, [(test["run"]["inputs"], ()) for test in tests])
        for test, result in zip(tests, results):
            print(f"{records.ref(test)}  stored {test['outcome']}, now {result['outcome']}"
                  f"{'' if result['outcome'] == test['outcome'] else '  DOES NOT REPRODUCE'}")
        if any(result["outcome"] != test["outcome"] for test, result in zip(tests, results)):
            raise SystemExit(1)
    elif args.command == "regress":
        report = regress(root, yaml.safe_load(args.proposal.read_text()))
        print_report(report)
    elif args.command == "accept":
        change = accept(root, yaml.safe_load(args.proposal.read_text()))
        print_report(records.read_ref(root, "regressions", change["regression"]))
        print(f"{records.ref(change)}: new versions {change['new_versions']}")
        for entry in change["reconciled"]:
            flag = "" if entry["as_regression_predicted"] else "  NOT AS THE REGRESSION PREDICTED"
            print(f"  {entry['before']} {entry['outcome_before']} -> {entry['after']} {entry['outcome_after']}{flag}")
    elif args.command in ("add-component", "add-alternative"):
        add = worker.add_component if args.command == "add-component" else worker.add_alternative
        component, actions = add(root, args.model, yaml.safe_load(args.proposal.read_text()))
        print(records.ref(component))
        for action in actions:
            print(f"  {action}")
    elif args.command == "import-trials-for":
        from mech_vivarium import ctgov
        new = [nct for nct in ctgov.with_results(args.condition) if not records.versions(root, "datasets", f"dataset-ctgov-{nct.lower()}")]
        print(f"{len(new)} trials on {args.condition!r} with posted results are not yet in; importing up to {args.limit}")
        for nct in new[:args.limit]:
            written = ctgov.import_trial(root, nct, args.model)
            print(f"  {nct}: {sum(a['wrote'] == 'passage' for a in written)} observations")
    elif args.command in ("import-trial", "import-nhanes"):
        from mech_vivarium import ctgov, nhanes
        found = ([action for nct in args.nct for action in ctgov.import_trial(root, nct, args.model)]
                 if args.command == "import-trial" else nhanes.import_nhanes(root, args.model))
        for action in found:
            print(f"  {action}")
    elif args.command == "import-hpo":
        from mech_vivarium import hpo
        for dataset, status in hpo.import_release(root, args.release):
            print(f"  {records.ref(dataset)}  {status}  {dataset['bytes']} bytes  {dataset['url']}")
    elif args.command == "remap-germline":
        from mech_vivarium import germline
        model = worker.current_model(root, args.model)
        for entry in germline.update_alternatives(root, model):
            print(f"alternative {entry['from']} -> {entry['to']}, now reads the gene dial")
        print(f"{len(germline.note_bridges(root))} bridging assumptions noted")
        print(f"{len(compare.refresh(root))} comparisons with alternatives recomputed")
        for entry in germline.remap(root, model):
            if "left" in entry:
                print(f"left {entry['left']}: {entry['why']}")
            else:
                moved = "" if entry["outcome_before"] == entry["outcome_after"] else "  OUTCOME CHANGED"
                print(f"{entry['from']} {entry['outcome_before']} {entry['ratio_before']} -> "
                      f"{entry['to']} {entry['outcome_after']} {entry['ratio_after']}{moved}")
    elif args.command == "sort-needs":
        from mech_vivarium import needs
        result = needs.sort_by_rules(root, args.model, yaml.safe_load(args.rules.read_text()), write=not args.dry_run)
        for name, claims in result["sorted"].items():
            print(f"{len(claims):4d}  {name}")
        print(f"{len(result['unsorted']):4d}  not sorted")
        for item in result["unsorted"]:
            print(f"      {item['id']}  {item['statement'][:150]}")
    elif args.command == "decide-by-hand":
        for record in worker.decide_by_hand(root, yaml.safe_load(args.decisions.read_text())):
            outcome = record["actions"][0]["outcome"] if record["actions"] else "not testable"
            print(f"{record['item']['target']}  {outcome}")
    elif args.command == "name-proteins":
        from mech_vivarium import definitions
        for component_id, by_reaction in yaml.safe_load(args.proteins.read_text()).items():
            written = definitions.name_proteins(root, component_id, by_reaction)
            print(f"  {records.ref(written) if written else component_id + ': unchanged'}")
    elif args.command == "lit":
        from mech_vivarium import literature
        if args.action == "search":
            results = literature.search(root, args.what, args.limit)
            for found in results:
                print(f"{found['pmid']}  {found['year']}  {found['journal']}  {'' if found['has_abstract'] else '[no abstract] '}{found['title']}")
            if not results:
                print("no papers found; PubMed needs every term to match, so try fewer words")
        elif args.action == "add-bib":
            if not args.papers:
                parser.error("lit add-bib needs --papers")
            for line in literature.add_from_bibliography(root, Path(args.what), args.papers):
                said = (f"{line['words']} words kept" if line.get("file") else "open full text already kept") if "words" in line else f"LEFT: {line['left']}"
                print(f"PMID:{line.get('pmid', '?')}  {line['author']} {line['year']}  {said}  {line['title'][:70]}")
        elif args.action == "add":
            if not args.file:
                parser.error("lit add needs --file")
            kept = literature.add_fulltext(root, args.what, args.file, args.sure)
            source = f"kept from {kept['added_from']}" if kept["added_from"] else "in the open full text already kept; the file was not used"
            print(f"PMID:{args.what.removeprefix('PMID:')}  {len(kept['text'].split())} words {source}  {kept['title']}")
        elif args.action == "tables":
            found = literature.tables(root, args.what, **({"lines": args.lines} if args.lines else {}))
            print("\n".join(literature.render_tables(found, args.table, args.quotes)))
        else:
            found = literature.paper(root, args.what, "fulltext" if args.full else "abstract")
            print(found["title"])
            lines = literature.matching_lines(found["text"], args.grep, args.around) if args.grep else found["text"].split("\n")
            print("\n".join(lines))
    elif args.command == "predict":
        from mech_vivarium import predictions
        given = yaml.safe_load(args.predictions.read_text())
        for prediction in given["predictions"]:
            written = predictions.record(root, given["model"], prediction, args.by)
            print(f"  {records.ref(written)}  {written['standing']}")
            for reading in written["readings"]:
                print(f"      {reading['name']}: {reading['predicted']:.4g} {reading['units']}")
    elif args.command == "predictions":
        from mech_vivarium import predictions
        moved = 0
        for prediction in records.latest(root, "predictions"):
            if prediction["model"] != args.model:
                continue
            print(f"{records.ref(prediction)}  [{prediction['kind']}, {prediction['standing']}]  {prediction['statement']}")
            if args.check:
                for reading in predictions.current(root, prediction):
                    moved += reading["moved"]
                    print(f"      {'MOVED ' if reading['moved'] else ''}{reading['name']}: {reading['predicted']:.4g} when written, "
                          f"{reading['now']:.4g} now ({reading['units']})")
        if args.check:
            print(f"{moved} readings have moved")
    elif args.command == "import-mondo":
        from mech_vivarium import mondo
        for dataset, status in mondo.import_release(root, args.release):
            print(f"{status}: {records.ref(dataset)}  {dataset['bytes']} bytes  {dataset['url']}")
    elif args.command == "phenotype":
        from mech_vivarium import phenotypes
        actions, rejected = phenotypes.record(root, yaml.safe_load(args.file.read_text()), args.by)
        for action in actions:
            print(f"  {action}")
        for entry in rejected:
            print(f"  TURNED AWAY {entry}")
        print(", ".join(f"{sum(1 for a in actions if a['wrote'] == kind)} {kind}s" for kind in ("condition", "phenotype", "expectation", "citation"))
              + f" written, {len(rejected)} turned away{'; nothing was written' if rejected else ''}")
        if rejected:
            raise SystemExit(1)
    elif args.command == "phenotypes":
        from mech_vivarium import phenotypes
        found = phenotypes.comparison(root, args.model, args.condition)
        print("\n".join(phenotypes.as_markdown(found) if args.markdown else phenotypes.as_text(found)))
        faults = phenotypes.faults(root) + [f"{entry['condition']}: {e['hp']['label']} is shown in health ({e['healthy']:.4g} {e['units']})"
                                            for entry in found for e in entry.get("shown_in_health", [])] \
            + [fault for entry in found for fault in phenotypes.adds_up(entry)]
        for fault in faults:
            print(f"  FAULT {fault}")
        print(f"{len(found)} conditions, {sum(1 for entry in found if entry['settable'])} run; {len(faults)} faults")
        if args.check and faults:
            raise SystemExit(1)
    elif args.command == "outcomes":
        import json
        from mech_vivarium import review
        found = review.outcomes(root)
        args.out.write_text(json.dumps(found, indent=1, sort_keys=True))
        print(f"{len(found)} live tests, {sum(1 for t in found.values() if t['outcome'] == 'agrees')} agree")
    elif args.command == "outcome-diff":
        import json
        from mech_vivarium import review
        base, head = json.loads(args.base.read_text()), json.loads(args.head.read_text())
        diff = review.outcome_diff(base, head)
        text = review.diff_markdown(diff, head)
        print(text)
        if args.out:
            args.out.write_text(text)
        if args.fail_on_removed and diff["removed"]:
            raise SystemExit(1)
    elif args.command == "review-packet":
        from mech_vivarium import review
        text = review.packet(Path.cwd(), args.base, args.head)
        args.out.write_text(text)
        print(f"{len(text.split())} words written to {args.out}")
    elif args.command == "amend":
        from mech_vivarium.changes import amend
        for action in amend(root, yaml.safe_load(args.amendment.read_text())):
            print(f"  {action}")
    elif args.command == "readings":
        from mech_vivarium import literature, readings
        if args.restate:
            done = readings.restate(root, args.model)
            for reference in done["restated"]:
                print(f"  restated {reference}")
            for reference in done["by_hand"]:
                print(f"  MOVED, and its sentences are plain text, so it needs a person: {reference}")
            for reference in literature.refresh_differences(root)["refreshed"]:
                print(f"  now cites the latest versions of what still differs: {reference}")
        found = readings.stale(root, args.model)
        moved = [f for f in found if f["moved"]]
        for f in (found if args.all else moved):
            against = "" if f["ratio"] is None else f"; {f['ratio']:.2f} of the measured {f['measured']:g}"
            print(f"  {'MOVED ' if f['moved'] else ''}{f['record']}  {f['name']}: {f['stored']:.4g} when written, {f['now']:.4g} now ({f['units']}){against}")
        doubt = readings.relations_in_doubt(found)
        for d in doubt:
            print(f"  RELATION IN DOUBT {d['record']} says {d['relation']}; model over measured {d['ratios']}")
        faults = literature.difference_faults(root)
        for fault in faults:
            what = "has no citation left that reports a difference" if not fault["left"] else "cites old versions, or citations that no longer differ"
            print(f"  DIFFERENCE {fault['difference']} {what}: {(fault['old_versions'] + fault['no_longer_differs'])[:4]}")
        print(f"{len(found)} readings in {len({f['record'] for f in found})} records; {len(moved)} have moved; "
              f"{len(doubt)} relations in doubt; {len(faults)} differences out of step with their citations")
        if args.check and (moved or faults):
            raise SystemExit(1)
    elif args.command == "cite":
        from mech_vivarium import literature
        if args.check:
            problems = literature.check(root, yaml.safe_load(args.findings.read_text()))
            for entry in problems:
                print(f"  WOULD BE TURNED AWAY {entry}")
            print(f"{len(problems)} problems")
            raise SystemExit(1 if problems else 0)
        actions, rejected = literature.ingest(root, yaml.safe_load(args.findings.read_text()), args.by)
        for action in actions:
            print(f"  {action}")
        for entry in rejected:
            print(f"  TURNED AWAY {entry}")
        print(f"{sum(1 for a in actions if a['wrote'] == 'citation')} citations and "
              f"{sum(1 for a in actions if a['wrote'] == 'difference')} differences written, {len(rejected)} turned away")
        if rejected:
            raise SystemExit(1)
    elif args.command == "sourcing":
        from mech_vivarium import literature
        model = records.read(root, "models", args.model)
        for component_id, found in literature.coverage(root, [c.rpartition("@v")[0] if "@v" in c else c for c in model["components"]]).items():
            print(f"{component_id}: {len(found['cited'])} of {found['parameters']} parameters cited, {len(found['differs'])} parts differ; "
                  f"not cited: {', '.join(found['uncited']) or 'none'}")
    elif args.command == "define-fluxes":
        from mech_vivarium import definitions
        for component_id, fluxes in yaml.safe_load(args.definitions.read_text()).items():
            for action in definitions.define(root, component_id, fluxes):
                print(f"  {action}")
        rerun = reconcile(root)  # tests pinned to the versions before the fluxes were made readable
        changed = [entry for entry in rerun if entry["outcome_before"] != entry["outcome_after"]]
        print(f"{len(rerun)} tests re-run against the new versions, {len(changed)} changed outcome")
        print(f"{len(compare.refresh(root))} comparisons with alternatives recomputed")
    elif args.command == "compare":
        done = compare.refresh(root)
        for alternative in compare.undecided(root):
            s = compare.latest_comparison(root, alternative)["summary"]
            print(f"{alternative['id']}: {s['compared']} tests compared, {s['differs']} differ "
                  f"({s['better']} where only the alternative agrees, {s['worse']} where only the model does), "
                  f"{s['not_runnable']} could not be run against it")
        print(f"{len(done)} recomputed")
    elif args.command == "retire-alternative-runs":
        alternatives = {c["id"] for c in records.latest(root, "components") if c.get("alternative_to")}
        retired = 0
        for test in records.latest(root, "tests"):
            against = sorted(alternatives & {r.rpartition("@v")[0] for r in test["compares"]["model"]})
            if against:
                records.append(root, "tests", {**test, "retired": "A stored run against an alternative component ("
                                               + ", ".join(against) + "). Alternatives are now compared with the model in "
                                               "comparison records, which are computed, not stored as tests."})
                retired += 1
        print(f"{retired} stored runs against alternatives retired")
        print(f"{len(compare.refresh(root))} comparisons computed")
    elif args.command == "reconcile":
        print(f"{len(stale_tests(root))} stale tests")
        for entry in reconcile(root):
            print(f"  {entry['before']} {entry['outcome_before']} -> {entry['after']} {entry['outcome_after']}")
    elif args.command == "work":
        model = args.model[0] if len(args.model) == 1 and records.versions(root, "models", args.model[0]) else args.model
        if args.need and args.target:
            parser.error("--need and --target both choose the items; give one")
        only = worker.waiting_on(root, args.need) if args.need else set(args.target) if args.target else None
        for record in worker.work(root, model, args.items, args.max_usd, args.commit, kinds=args.kind, only=only,
                                  parallel=args.parallel, again_declined=args.retry_declined,
                                  **({"ask": llm.asking(args.ask_model)} if args.ask_model else {})):
            item = record["item"]
            print(f"{records.ref(record)}  {item['kind']} {item['target']}  ${record['llm']['cost_usd']:.2f}")
            if "error" in record:
                print(f"  ERROR {record['error']}")
            for action in record["actions"]:
                print(f"  {action}")
    elif args.command == "site":
        print(site.build(root, args.out, args.model))
    elif args.command == "migrate-passages":
        for passage_id, claim_ids in migrate.passages_from_claims(root).items():
            passage = records.read(root, "passages", passage_id)
            decision, _ = worker.decide_split(root, passage, migrate.earlier_tests(root, claim_ids))
            result = migrate.carry_over(root, passage_id, claim_ids, decision)
            print(f"{passage_id}: {len(claim_ids)} old claims -> {len(result['claims'])} claims, "
                  f"{len(result['carried'])} tests carried, not carried: {result['tests_not_carried'] or 'none'}")
    elif args.command == "refine-coupling":
        for entry in refine_coupling(root):
            moved = "" if entry["outcome_before"] == entry["outcome_after"] else "  OUTCOME CHANGED"
            print(f"{entry['from']} {entry['outcome_before']} {entry['value_before']:.4g} -> "
                  f"{entry['to']} {entry['outcome_after']} {entry['value_after']:.4g}{moved}")
    elif args.command == "fold-duplicates":
        for entry in fold_duplicates(root):
            print(f"kept {entry['kept']}, folded {entry['folded']}")
    elif args.command == "review-tests":
        for test, decision, actions in worker.review_tests(root):
            print(f"{records.ref(test)}  {decision['verdict']}  {decision['note'][:110]}")
            for action in actions:
                for new in action["with"]:
                    print(f"    -> {new['test']} {new['outcome']}  {new['claim']}")
    elif args.command == "queue":
        for item in queue(root):
            print(f"{item['category']}  {item['score']:5.1f}  {item['kind']:11s} {item['target']}\n      {item['why']}")
    elif args.command == "state":
        print(state_markdown(root), end="")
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
        views = records.assumption_views(root)
        for assumption in records.latest(root, "assumptions"):
            view = views[assumption["id"]]
            rows.append((len(view["dependents"]), len(view["coverage"]), len(view["explains"]),
                         assumption["kind"], assumption["id"]))
        print("weight attention explains kind        id")
        for weight, attention, explains, kind, assumption_id in sorted(rows, reverse=True):
            print(f"{weight:6d} {attention:9d} {explains:8d} {kind:11s} {assumption_id}")
