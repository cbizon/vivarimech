"""Import a BioModels entry as a component and as claims.

A published model is three things at once: an executable component, a parameter
set, and a set of claims about structure. Importing one writes

- a component record with the SBML file next to it, pinned by hash;
- one claim per reaction (what the model says is connected to what) and, if asked,
  one per parameter value;
- one bridging assumption shared by all of those claims: that the model is evidence
  independent of this library. A parameter in a published model is usually
  inherited, so every such claim has provenance depth -1, a pointer to earlier work.

``search`` and ``fetch`` talk to the BioModels REST API. ``import_model`` works from
a local SBML file, so an entry already on disk needs no network.
"""

import datetime
import hashlib
import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from mech_vivarium import records
from mech_vivarium.dismech_import import BRIDGES
from mech_vivarium.roadrunner_process import load_runner

API = "https://www.ebi.ac.uk/biomodels"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
# identifiers.org collection -> (context group, CURIE prefix)
COLLECTIONS = {
    "taxonomy": ("species", "NCBITaxon"), "bto": ("anatomy", "BTO"), "uniprot": ("proteins", "UniProtKB"),
    "chebi": ("chemicals", None), "go": ("processes", None), "doid": ("diseases", None),
    "pubmed": ("publications", "PMID"),
}


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "mech-prototype"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def search(query: str, limit: int = 20) -> dict:
    """Search BioModels. Returns ``{"matches": n, "models": [{id, name, format, url}]}``."""
    found = json.loads(_get(f"{API}/search?{urllib.parse.urlencode({'query': query, 'format': 'json', 'numResults': limit})}"))
    return {"matches": int(found["matches"]),
            "models": [{key: model.get(key) for key in ("id", "name", "format", "url")} for model in found["models"]]}


def fetch(model_id: str, directory: Path) -> Path:
    """Download a BioModels entry's main model file into ``directory``."""
    entry = json.loads(_get(f"{API}/{model_id}?format=json"))
    name = entry["files"]["main"][0]["name"]
    path = Path(directory) / Path(name).name
    path.write_bytes(_get(f"{API}/model/download/{model_id}?{urllib.parse.urlencode({'filename': name})}"))
    return path


def _annotations(element) -> dict[str, list[str]]:
    """identifiers.org annotations on an SBML element, as ``{group: [CURIE]}``."""
    found: dict[str, list[str]] = {}
    annotation = element.find("{*}annotation")
    for item in annotation.iter(f"{RDF}li") if annotation is not None else ():
        resource = item.get(f"{RDF}resource", "")
        if "identifiers.org/" not in resource:
            continue
        collection, _, identifier = resource.split("identifiers.org/", 1)[1].partition("/")
        if collection in COLLECTIONS:
            group, prefix = COLLECTIONS[collection]
            curie = f"{prefix}:{identifier}" if prefix else identifier
            if curie not in found.setdefault(group, []):
                found[group].append(curie)
    return found


def read_sbml(path: Path) -> dict:
    """Name, annotations, species, parameters and reactions of an SBML model."""
    model = ET.parse(path).getroot().find("{*}model")
    runner = load_runner(str(path))
    rr_model = runner.model
    names = {element.get("id"): element.get("name") or element.get("id")
             for tag in ("species", "parameter", "reaction") for element in model.findall(f".//{{*}}{tag}")}
    reactions = []
    for reaction in model.findall(".//{*}reaction"):
        def members(tag):
            parent = reaction.find(f"{{*}}{tag}")
            return [ref.get("species") for ref in parent] if parent is not None else []
        reactions.append({"id": reaction.get("id"), "name": names[reaction.get("id")],
                          "reactants": members("listOfReactants"), "products": members("listOfProducts"),
                          "modifiers": members("listOfModifiers")})
    return {
        "name": model.get("name") or model.get("id"),
        "annotations": _annotations(model),
        "species": [{"id": sid, "name": names.get(sid, sid)} for sid in rr_model.getFloatingSpeciesIds()],
        "species_annotations": {s.get("id"): _annotations(s) for s in model.findall(".//{*}species")},
        "parameters": [{"id": pid, "name": names.get(pid, pid), "value": float(runner[pid])}
                       for pid in rr_model.getGlobalParameterIds()],
        "reactions": reactions,
    }


def _context(model: dict, species_ids=None) -> dict:
    """Model-level terms, plus those on the named species (all species if not given)."""
    merged = {group: list(curies) for group, curies in model["annotations"].items() if group != "publications"}
    for species_id, annotations in model["species_annotations"].items():
        if species_ids is None or species_id in species_ids:
            for group, curies in annotations.items():
                merged.setdefault(group, []).extend(c for c in curies if c not in merged.get(group, []))
    context = {group: [{"id": curie, "label": None} for curie in curies] for group, curies in merged.items()}
    taxa = context.pop("species", [])
    context["species"] = taxa[0] if taxa else None
    return context


def _side(members: list[str]) -> str:
    return " + ".join(members) if members else "(nothing)"


def import_model(sbml: Path, model_id: str, root, target_species: dict, claims=("reactions",), model: str | None = None) -> dict:
    """Write a component for the model and claims for what it asserts.

    ``claims`` chooses which claims to write: ``reactions``, ``parameters`` or both.
    Repeating an import skips what is already there.
    """
    unknown = set(claims) - {"reactions", "parameters"}
    if unknown:
        raise ValueError(f"claims can be reactions and parameters, got {sorted(unknown)}")
    data = Path(sbml).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    sbml_model = read_sbml(sbml)
    today = datetime.date.today().isoformat()
    publications = sbml_model["annotations"].get("publications", [])
    source = {"resource": "BioModels", "id": model_id, "url": f"{API}/{model_id}", "sha256": digest,
              "publications": publications}
    written = {"components": [], "claims": [], "assumptions": [], "skipped": []}

    component_id = f"biomodels-{model_id.lower()}"
    if records.versions(root, "components", component_id):
        written["skipped"].append(component_id)
    else:
        directory = records.record_path(root, "components", component_id, 1).parent
        directory.mkdir(parents=True)
        (directory / "v1.xml").write_bytes(data)
        inherited = f"Inherited from {model_id} ({', '.join(publications) or 'no publication annotated'}). " \
                    "Not traced to an originating measurement."
        records.append(root, "components", {
            "id": component_id,
            "name": sbml_model["name"],
            "description": f"{sbml_model['name']}, imported unchanged from BioModels entry {model_id}. "
                           f"{len(sbml_model['species'])} species, {len(sbml_model['reactions'])} reactions, "
                           f"{len(sbml_model['parameters'])} parameters. Units and time base are the model's own.",
            "source": source,
            "model": {"file": "v1.xml", "format": "sbml", "sha256": digest},
            "inputs": [],
            "outputs": [{"name": s["id"], "units": "model units", "description": s["name"]} for s in sbml_model["species"]],
            "parameters": [{"name": p["id"], "units": "model units", "basis": inherited} for p in sbml_model["parameters"]],
            "context": {**_context(sbml_model), "condition": "As published; not assessed here.",
                        "ranges": "Not stated in the model file.", "timescale": "Not stated in the model file."},
            "evidence": publications,
            "created": today,
        })
        written["components"].append(component_id)

    assumption_id = f"assume-bridge-computational-{model_id.lower()}"
    if not records.versions(root, "assumptions", assumption_id):
        claim_text, alternative = BRIDGES["COMPUTATIONAL"]
        fill = {"about": f"what {model_id} asserts", "disease": sbml_model["name"], "species": target_species["label"]}
        records.append(root, "assumptions", {
            "id": assumption_id,
            "claim": claim_text.format(**fill),
            "kind": "bridging",
            "context": {"species": target_species, "evidence_source": "COMPUTATIONAL", "source": source},
            "applies_to": [],
            "evidence": {"for": [], "against": []},
            "alternative": alternative.format(**fill),
            "standing": "Unexamined. Written at import. A published model's structure and parameters are usually "
                        "inherited from earlier models; none of them has been traced to a measurement here.",
            "created": today,
        })
        written["assumptions"].append(assumption_id)

    def claim(section: str, label: str, statement: str, species_ids, about: dict):
        claim_id = f"claim-biomodels-{hashlib.sha1(f'{model_id}|{section}|{label}'.encode()).hexdigest()[:10]}"
        if records.versions(root, "claims", claim_id):
            written["skipped"].append(claim_id)
            return
        records.append(root, "claims", {
            "id": claim_id,
            "statement": statement,
            "kind": "assertion",
            "source": {"reference": publications[0] if publications else f"biomodels:{model_id}",
                       "title": sbml_model["name"], "via": {**source, "path": f"{section}/{label}"}},
            "supports": "SUPPORT",
            "about": {"section": section, "labels": [label], **about},
            "context": {**_context(sbml_model, species_ids), "evidence_source": "COMPUTATIONAL",
                        **({"model": model} if model else {})},
            "data": None,
            "depth": -1,
            "strength": "A statement of what a published model contains, read from its file. It says the authors "
                        "built the model this way, not that the biology was measured to be so. Where the value or "
                        "structure came from has not been traced.",
            "assumptions": [assumption_id],
            "created": today,
        })
        written["claims"].append(claim_id)

    if "reactions" in claims:
        for reaction in sbml_model["reactions"]:
            modifiers = f", modified by {', '.join(reaction['modifiers'])}" if reaction["modifiers"] else ""
            claim("reactions", reaction["id"],
                  f"{model_id} ({sbml_model['name']}) has reaction {reaction['id']} ({reaction['name']}): "
                  f"{_side(reaction['reactants'])} -> {_side(reaction['products'])}{modifiers}.",
                  {*reaction["reactants"], *reaction["products"], *reaction["modifiers"]},
                  {key: reaction[key] for key in ("reactants", "products", "modifiers")})
    if "parameters" in claims:
        for parameter in sbml_model["parameters"]:
            claim("parameters", parameter["id"],
                  f"{model_id} ({sbml_model['name']}) sets {parameter['id']} ({parameter['name']}) to "
                  f"{parameter['value']:g} in the model's own units.",
                  set(), {"value": parameter["value"]})
    return written
