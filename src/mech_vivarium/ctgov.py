"""Posted results of registered trials, from ClinicalTrials.gov.

A trial's record is one dataset. Each baseline measure and each outcome measure with posted
results becomes one observation: the measure, its units and time frame, and the value for
every arm, written out as a sentence per arm so each can be quoted exactly.
"""

import json

from mech_vivarium import datasets, records

API = "https://clinicaltrials.gov/api/v2/studies"
RESOURCE = "ClinicalTrials.gov"
COLUMNS = [
    {"name": "resultsSection.baselineCharacteristicsModule.measures", "meaning": "Characteristics of each arm at baseline"},
    {"name": "resultsSection.outcomeMeasuresModule.outcomeMeasures", "meaning": "Each outcome: units, time frame, value and dispersion per arm"},
    {"name": "protocolSection", "meaning": "What the trial was: conditions, arms, interventions, eligibility"},
]
SPREAD = {"Standard Deviation": "SD", "Standard Error": "SE", "STANDARD_DEVIATION": "SD", "STANDARD_ERROR": "SE",
          "Inter-Quartile Range": "interquartile range", "INTER_QUARTILE_RANGE": "interquartile range",
          "Full Range": "range", "FULL_RANGE": "range", "95% Confidence Interval": "95% CI"}
PARAM = {"MEAN": "mean", "MEDIAN": "median", "NUMBER": "number", "COUNT_OF_PARTICIPANTS": "participants",
         "LEAST_SQUARES_MEAN": "least-squares mean", "GEOMETRIC_MEAN": "geometric mean", "COUNT_OF_UNITS": "count"}


def _value(measurement: dict, spread: str | None) -> str | None:
    if measurement.get("value") in (None, "", "NA"):
        return None
    text = measurement["value"]
    if measurement.get("spread"):
        text += f" ({spread or 'spread'} {measurement['spread']})"
    elif measurement.get("lowerLimit") and measurement.get("upperLimit"):
        text += f" ({spread or 'range'} {measurement['lowerLimit']} to {measurement['upperLimit']})"
    return text


def render_measure(nct: str, kind: str, measure: dict) -> str | None:
    """One measure as text: a heading, then a sentence per arm and row. None if no values were posted."""
    groups = {group["id"]: group["title"] for group in measure.get("groups", [])}
    counts = {count["groupId"]: count["value"] for denom in measure.get("denoms", [])[:1] for count in denom["counts"]}
    spread = SPREAD.get(measure.get("dispersionType"), measure.get("dispersionType"))
    param = PARAM.get(measure.get("paramType"), (measure.get("paramType") or "value").lower())
    units = measure.get("unitOfMeasure") or ""
    lines = []
    for row in measure.get("classes", []):
        for category in row.get("categories", []):
            label = " / ".join(part for part in (row.get("title"), category.get("title")) if part)
            for measurement in category.get("measurements", []):
                value = _value(measurement, spread)
                if value is None:
                    continue
                arm = groups.get(measurement["groupId"], measurement["groupId"])
                arm = arm[:-4] if arm.lower().endswith(" arm") else arm
                size = f" (n={counts[measurement['groupId']]})" if measurement["groupId"] in counts else ""
                lines.append(f"In the {arm} arm{size}{', ' + label if label else ''}: {param} {value} {units}.".replace(" .", "."))
    if not lines:
        return None
    heading = f"{RESOURCE} {nct}, {kind}: {measure['title']}"
    heading += f", measured at {measure['timeFrame']}" if measure.get("timeFrame") else ""
    heading += f", in {units}." if units else "."
    about = f" {' '.join(measure['description'].split())[:600]}" if measure.get("description") else ""
    analyses = [f"Comparison of arms: {a['paramType']} {a['paramValue']}"
                + (f" ({a['dispersionType'].replace('_', ' ').lower()} {a['dispersionValue']})" if a.get("dispersionValue") else "")
                + (f", 95% CI {a['ciLowerLimit']} to {a['ciUpperLimit']}" if a.get("ciLowerLimit") and a.get("ciUpperLimit") else "")
                + (f", p {a['pValue']}" if a.get("pValue") else "") + "."
                for a in measure.get("analyses", []) if a.get("paramType") and a.get("paramValue")]
    return " ".join([heading + about, *lines, *analyses])


def observations(nct: str, study: dict) -> list[dict]:
    """Every baseline and outcome measure with posted values: ``{"path", "text"}``."""
    results = study.get("resultsSection", {})
    found = []
    for index, measure in enumerate(results.get("baselineCharacteristicsModule", {}).get("measures", [])):
        counts = results["baselineCharacteristicsModule"].get("denoms", [])
        text = render_measure(nct, "baseline", {**measure, "groups": results["baselineCharacteristicsModule"].get("groups", []),
                                                "denoms": counts})
        if text:
            found.append({"path": f"resultsSection/baselineCharacteristicsModule/measures/{index}", "text": text})
    for index, measure in enumerate(results.get("outcomeMeasuresModule", {}).get("outcomeMeasures", [])):
        text = render_measure(nct, f"{measure.get('type', 'other').lower()} outcome", measure)
        if text:
            found.append({"path": f"resultsSection/outcomeMeasuresModule/outcomeMeasures/{index}", "text": text})
    return found


def with_results(condition: str, get=datasets.fetch) -> list[str]:
    """Registry numbers of the trials on a condition that have posted results, up to 100."""
    import urllib.parse
    query = urllib.parse.urlencode({"query.cond": condition, "filter.advanced": "AREA[HasResults]true", "fields": "NCTId", "pageSize": 100})
    found = json.loads(get(f"{API}?{query}"))
    return [study["protocolSection"]["identificationModule"]["nctId"] for study in found.get("studies", [])]


def arms(study: dict) -> str:
    """The trial's arms and what each received, as one line for the passage's context."""
    listed = study["protocolSection"].get("armsInterventionsModule", {}).get("armGroups", [])
    return "; ".join(f"{arm['label']}: {' '.join((arm.get('description') or '').split())[:240]}" for arm in listed)


def import_trial(root, nct: str, model: str | None = None, get=datasets.fetch) -> list[dict]:
    """Record a trial as a dataset and its posted results as passages. Returns what was written."""
    raw = get(f"{API}/{nct}?format=json")
    study = json.loads(raw)
    protocol = study["protocolSection"]
    title = protocol["identificationModule"]["briefTitle"]
    conditions = protocol.get("conditionsModule", {}).get("conditions", [])
    dataset, status = datasets.register(
        root, f"dataset-ctgov-{nct.lower()}", raw, name=f"{nct}: {title}", resource=RESOURCE, url=f"{API}/{nct}?format=json",
        file="study.json", description=f"Registry record of {nct}. Arms: {arms(study) or 'not listed'}", columns=COLUMNS,
        terms="Public registry data. Results are posted by the sponsor and are not peer reviewed.")
    actions = [{"wrote": "dataset", "ref": records.ref(dataset), "status": status}]
    context = {"disease": {"id": None, "label": conditions[0] if conditions else None}, "species": datasets.HUMAN,
               **({"model": model} if model else {})}
    assumption = datasets.data_assumption(
        root, "assume-data-ctgov-posted-results",
        "Results posted on ClinicalTrials.gov are the trial's results as analysed, for the arms and populations named.",
        "Posted results are sponsor-entered and not peer reviewed; an entry may be wrong, selective in what is "
        "posted, or describe a population that the arm title does not make clear.",
        "Unexamined. Written when the first trial was imported.", {"species": datasets.HUMAN})
    for item in observations(nct, study):
        passage, state = datasets.observe(
            root, item["text"], reference=f"clinicaltrials:{nct}", title=title, datasets=[dataset],
            query={"path": item["path"]}, context=context, assumptions=[assumption],
            explanation="Posted trial results, written out from the registry record. Arms: " + arms(study))
        actions.append({"wrote": "passage", "ref": records.ref(passage), "status": state})
    return actions
