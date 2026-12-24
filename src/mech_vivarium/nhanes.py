"""Per-person measurements from the US National Health and Nutrition Examination Survey.

Each data file of each survey cycle is one dataset. An observation is a summary computed
from the people in those files by a query in ``QUERIES``: who is included, which variable,
and how they are grouped. The same query on the same files always gives the same text.

Statistics are unweighted: they describe the people examined, not the US population. That
is recorded as an assumption on every observation.
"""

import io

import pandas

from mech_vivarium import datasets, passages, records

RESOURCE = "NHANES"
URL = "https://wwwn.cdc.gov/Nchs/Data/Nhanes/Public/{year}/DataFiles/{file}_{suffix}.xpt"
CYCLES = {"2011-2012": ("2011", "G"), "2013-2014": ("2013", "H"), "2015-2016": ("2015", "I")}
FILES = {
    "DEMO": ("Demographics", [
        {"name": "SEQN", "meaning": "Respondent sequence number; joins the files"},
        {"name": "RIAGENDR", "meaning": "Sex: 1 male, 2 female"},
        {"name": "RIDAGEYR", "units": "years", "meaning": "Age at screening, top-coded at 80"},
        {"name": "RIDEXPRG", "meaning": "Pregnancy status at examination: 1 pregnant"}]),
    "CUSEZN": ("Serum copper, selenium and zinc", [
        {"name": "LBXSCU", "units": "microgram/dL", "meaning": "Serum copper"},
        {"name": "LBXSZN", "units": "microgram/dL", "meaning": "Serum zinc"},
        {"name": "LBXSSE", "units": "microgram/L", "meaning": "Serum selenium"}]),
    "DR1TOT": ("Dietary interview, total nutrient intakes, first day", [
        {"name": "DR1DRSTZ", "meaning": "Dietary recall status: 1 reliable and met the minimum criteria"},
        {"name": "DR1TCOPP", "units": "mg", "meaning": "Copper from food and beverages on the recall day"},
        {"name": "DR1TZINC", "units": "mg", "meaning": "Zinc from food and beverages on the recall day"},
        {"name": "DR1TIRON", "units": "mg", "meaning": "Iron from food and beverages on the recall day"}]),
    "BMX": ("Body measures", [
        {"name": "BMXWT", "units": "kg", "meaning": "Body weight"}]),
    "HSCRP": ("High-sensitivity C-reactive protein", [
        {"name": "LBXHSCRP", "units": "mg/L", "meaning": "Serum C-reactive protein, a marker of inflammation"}]),
    "FERTIN": ("Ferritin", [
        {"name": "LBXFER", "units": "ng/mL", "meaning": "Serum ferritin, a marker of iron stores; measured in women and children only"}]),
}
# Files that exist only in some cycles. The rest exist in all three.
ONLY_IN = {"HSCRP": {"2015-2016"}, "FERTIN": {"2015-2016"}}
POPULATIONS = {
    "men": ("men aged 20 and over", "RIAGENDR == 1 and RIDAGEYR >= 20"),
    "women": ("women aged 20 and over who were not pregnant", "RIAGENDR == 2 and RIDAGEYR >= 20 and RIDEXPRG != 1"),
    "women 20-44": ("women aged 20 to 44", "RIAGENDR == 2 and RIDAGEYR >= 20 and RIDAGEYR <= 44"),
}
MEASURES = {"LBXSCU": ("serum copper", "microgram/dL"), "LBXSZN": ("serum zinc", "microgram/dL"),
            "LBXHSCRP": ("serum C-reactive protein", "mg/L")}
# who, what is summarized, and how the people are grouped
QUERIES = [
    {"id": "serum-copper-men", "population": "men", "measure": "LBXSCU"},
    {"id": "serum-copper-women", "population": "women", "measure": "LBXSCU"},
    {"id": "serum-zinc-men", "population": "men", "measure": "LBXSZN"},
    {"id": "serum-zinc-women", "population": "women", "measure": "LBXSZN"},
    {"id": "serum-copper-by-copper-intake-men", "population": "men", "measure": "LBXSCU",
     "thirds_of": ("DR1TCOPP", "dietary copper intake", "mg/day")},
    {"id": "serum-copper-by-copper-intake-women", "population": "women", "measure": "LBXSCU",
     "thirds_of": ("DR1TCOPP", "dietary copper intake", "mg/day")},
    {"id": "serum-copper-by-zinc-intake-men", "population": "men", "measure": "LBXSCU",
     "thirds_of": ("DR1TZINC", "dietary zinc intake", "mg/day")},
    {"id": "serum-copper-by-pregnancy", "population": "women 20-44", "measure": "LBXSCU",
     "split": ("RIDEXPRG == 1", "pregnant", "not pregnant")},
    # added 2026-12-24
    {"id": "serum-zinc-by-zinc-intake-men", "population": "men", "measure": "LBXSZN",
     "thirds_of": ("DR1TZINC", "dietary zinc intake", "mg/day")},
    {"id": "serum-copper-by-iron-intake-men", "population": "men", "measure": "LBXSCU",
     "thirds_of": ("DR1TIRON", "dietary iron intake", "mg/day")},
    {"id": "serum-copper-by-body-weight-men", "population": "men", "measure": "LBXSCU",
     "thirds_of": ("BMXWT", "body weight", "kg")},
    {"id": "serum-copper-by-body-weight-women", "population": "women", "measure": "LBXSCU",
     "thirds_of": ("BMXWT", "body weight", "kg")},
    {"id": "serum-copper-by-crp-men", "population": "men", "measure": "LBXSCU", "cycles": "2015-2016",
     "thirds_of": ("LBXHSCRP", "serum C-reactive protein", "mg/L")},
    {"id": "serum-copper-by-crp-women", "population": "women", "measure": "LBXSCU", "cycles": "2015-2016",
     "thirds_of": ("LBXHSCRP", "serum C-reactive protein", "mg/L")},
    {"id": "serum-copper-by-ferritin-women", "population": "women 20-44", "measure": "LBXSCU", "cycles": "2015-2016",
     "thirds_of": ("LBXFER", "serum ferritin", "ng/mL")},
    {"id": "serum-copper-by-age-men", "population": "men", "measure": "LBXSCU",
     "bands_of": ("RIDAGEYR", "age", "years", [20, 40, 60, 200])},
    {"id": "serum-copper-by-age-women", "population": "women", "measure": "LBXSCU",
     "bands_of": ("RIDAGEYR", "age", "years", [20, 50, 200])},
    # added 2026-12-23: the inflammation a group carries, so a test of the group can set it
    {"id": "crp-men", "population": "men", "measure": "LBXHSCRP", "cycles": "2015-2016"},
    {"id": "crp-women", "population": "women", "measure": "LBXHSCRP", "cycles": "2015-2016"},
    {"id": "crp-by-age-men", "population": "men", "measure": "LBXHSCRP", "cycles": "2015-2016",
     "bands_of": ("RIDAGEYR", "age", "years", [20, 40, 60, 200])},
    {"id": "crp-by-age-women", "population": "women", "measure": "LBXHSCRP", "cycles": "2015-2016",
     "bands_of": ("RIDAGEYR", "age", "years", [20, 50, 200])},
    {"id": "crp-by-body-weight-men", "population": "men", "measure": "LBXHSCRP", "cycles": "2015-2016",
     "thirds_of": ("BMXWT", "body weight", "kg")},
    {"id": "crp-by-body-weight-women", "population": "women", "measure": "LBXHSCRP", "cycles": "2015-2016",
     "thirds_of": ("BMXWT", "body weight", "kg")},
    {"id": "crp-by-pregnancy", "population": "women 20-44", "measure": "LBXHSCRP", "cycles": "2015-2016",
     "split": ("RIDEXPRG == 1", "pregnant", "not pregnant")},
]
TITLE = "National Health and Nutrition Examination Survey, 2011-2016"


def read_xpt(content: bytes) -> pandas.DataFrame:
    return pandas.read_sas(io.BytesIO(content), format="xport")


def _summary(values: pandas.Series, units: str) -> str:
    q = values.quantile([0.025, 0.25, 0.5, 0.75, 0.975])
    return (f"mean {values.mean():.1f} {units} (SD {values.std():.1f}), median {q[0.5]:.1f}, "
            f"25th to 75th percentile {q[0.25]:.1f} to {q[0.75]:.1f}, "
            f"2.5th to 97.5th percentile {q[0.025]:.1f} to {q[0.975]:.1f} {units}")


def render(people: pandas.DataFrame, query: dict) -> str:
    """The observation a query makes of the joined files, as text."""
    who, condition = POPULATIONS[query["population"]]
    measure, units = MEASURES[query["measure"]]
    included = people.query(condition).dropna(subset=[query["measure"]])
    lead = f"NHANES {query.get('cycles', '2011-2016')}, unweighted, {who}"
    if "bands_of" in query:
        column, label, column_units, edges = query["bands_of"]
        parts = []
        for low, high in zip(edges, edges[1:]):
            group = included[(included[column] >= low) & (included[column] < high)]
            span = f"{low} and over" if high >= 200 else f"{low} to {high - 1}"
            parts.append(f"In those aged {span} (n={len(group)}), {measure} was {_summary(group[query['measure']], units)}.")
        return f"{lead} (n={len(included)}), by {label}. " + " ".join(parts)
    if "thirds_of" in query:
        column, label, column_units = query["thirds_of"]
        from_recall = column.startswith("DR1")
        if from_recall:
            included = included[included["DR1DRSTZ"] == 1]
        included = included.dropna(subset=[column])
        thirds = pandas.qcut(included[column], 3, labels=["lowest", "middle", "highest"])
        parts = []
        for third in ("lowest", "middle", "highest"):
            group = included[thirds == third]
            parts.append(f"In the {third} third of {label} ({group[column].min():.2f} to {group[column].max():.2f} {column_units}, "
                         f"median {group[column].median():.2f}; n={len(group)}), {measure} was {_summary(group[query['measure']], units)}.")
        how = (f"with a reliable 24-hour dietary recall (n={len(included)}), grouped by thirds of {label} from food and beverages"
               if from_recall else f"with a measured {label} (n={len(included)}), grouped by thirds of {label}")
        return f"{lead} {how}. " + " ".join(parts)
    if "split" in query:
        condition, yes, no = query["split"]
        inside = included.query(condition)
        outside = included.drop(inside.index)
        return (f"{lead} (n={len(included)}). In those who were {yes} (n={len(inside)}), {measure} was "
                f"{_summary(inside[query['measure']], units)}. In those who were {no} (n={len(outside)}), {measure} was "
                f"{_summary(outside[query['measure']], units)}.")
    return f"{lead} (n={len(included)}): {measure} was {_summary(included[query['measure']], units)}."


def join(frames: dict) -> pandas.DataFrame:
    """One row per person: ``frames`` is ``{cycle: {file: DataFrame}}``."""
    cycles = []
    for tables in frames.values():
        people = tables["DEMO"]
        for name in FILES:
            if name != "DEMO" and name in tables:  # a file a cycle does not have leaves its columns empty
                people = people.merge(tables[name][["SEQN", *[c["name"] for c in FILES[name][1]]]], on="SEQN", how="left")
        cycles.append(people)
    return pandas.concat(cycles, ignore_index=True)


def register_files(root, get=datasets.fetch) -> dict:
    """Fetch and record every file of every cycle. Returns ``{cycle: {file: dataset record}}``."""
    registered = {}
    for cycle, (year, suffix) in CYCLES.items():
        registered[cycle] = {}
        for file, (label, columns) in FILES.items():
            if cycle not in ONLY_IN.get(file, CYCLES):
                continue
            url = URL.format(year=year, file=file, suffix=suffix)
            dataset_id = f"dataset-nhanes-{file.lower()}-{suffix.lower()}"
            if records.versions(root, "datasets", dataset_id) and datasets.cache_path(root, records.read(root, "datasets", dataset_id)).exists():
                registered[cycle][file] = records.read(root, "datasets", dataset_id)
                continue
            registered[cycle][file], _ = datasets.register(
                root, dataset_id, get(url), name=f"NHANES {cycle}: {label}", resource=RESOURCE, url=url,
                file=f"{file}_{suffix}.xpt", description=f"{label}, one row per examined person, survey cycle {cycle}.",
                columns=columns, terms="Public-use files from the US National Center for Health Statistics.")
    return registered


def people(root, registered: dict) -> pandas.DataFrame:
    return join({cycle: {file: read_xpt(datasets.content(root, dataset)) for file, dataset in files.items()}
                 for cycle, files in registered.items()})


def import_nhanes(root, model: str | None = None, get=datasets.fetch) -> list[dict]:
    """Record the NHANES files as datasets and each query's result as a passage."""
    registered = register_files(root, get)
    used = [dataset for files in registered.values() for dataset in files.values()]
    actions = [{"wrote": "dataset", "ref": records.ref(dataset)} for dataset in used]
    context = {"disease": None, "species": datasets.HUMAN, **({"model": model} if model else {})}
    assumptions = [
        datasets.data_assumption(
            root, "assume-data-nhanes-unweighted",
            "Unweighted statistics of the people NHANES examined describe free-living US adults well enough to "
            "compare with a model of a healthy adult.",
            "NHANES oversamples some groups and the trace-metal measurements are on a one-third subsample; "
            "weighted estimates would differ, and the sample includes people with disease, inflammation and "
            "oral contraceptive or oestrogen use, all of which raise serum copper.",
            "Unexamined. Written when NHANES was first imported.", {"species": datasets.HUMAN}),
        datasets.data_assumption(
            root, "assume-data-nhanes-one-day-recall",
            "Copper, zinc and iron intake from one 24-hour recall, from food and beverages only, ranks people by "
            "their usual intake.",
            "One day is a noisy measure of usual intake and supplements are left out, so thirds of recalled "
            "intake overlap heavily in usual intake and any relationship with serum levels is flattened.",
            "Unexamined. Written when NHANES was first imported.", {"species": datasets.HUMAN}),
    ]
    table = people(root, registered)
    for query in QUERIES:
        passage, state = datasets.observe(
            root, render(table, query), reference=f"NHANES:{query['id']}", title=TITLE, datasets=used,
            query={key: list(value) if isinstance(value, tuple) else value for key, value in query.items()},
            context=context, assumptions=assumptions if str(query.get("thirds_of", [""])[0]).startswith("DR1") else assumptions[:1],
            explanation="Computed from the per-person files; the query names who was included and how they were grouped.")
        actions.append({"wrote": "passage", "ref": records.ref(passage), "status": state})
    return actions


def recompute(root, passage: dict) -> bool:
    """Whether a stored NHANES observation is still what its query gives on its datasets."""
    attachment = next(a for a in passage["attachments"] if a.get("resource") == RESOURCE)
    registered = {}
    for reference in attachment["dataset"]:
        dataset = records.read_ref(root, "datasets", reference)
        file, suffix = dataset["file"].removesuffix(".xpt").rsplit("_", 1)
        cycle = next(c for c, (_, s) in CYCLES.items() if s == suffix)
        registered.setdefault(cycle, {})[file] = dataset
    query = next(q for q in QUERIES if q["id"] == attachment["query"]["id"])
    return passages.squash(render(people(root, registered), query)) == passage["text"]
