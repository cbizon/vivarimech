"""What each flux of a component is.

A flux in a model file is a name and a rate expression. That is not enough to test: a claim
is about a process someone measured, and a flux that means nothing beyond its equation cannot
be matched to one. A definition says what process the flux stands for, where the material
comes from and goes, its units, and what measurement it corresponds to, or that nothing
measures it directly. It also names the output a test reads the flux through.

Definitions are records of their own, one per component, so that describing a model does not
make a new version of it. Making a flux readable does: it adds an output to the model.
"""

import datetime

import antimony

from mech_vivarium import composite, records
from mech_vivarium.roadrunner_process import model_ids

FIELDS = ("reaction", "readable_as", "label", "meaning", "from", "to", "units", "measured_as")
# ``leaves_body`` names the substance a flux carries out of the body for good ("copper"), so that the
# routes out can be set side by side. A flux that returns material the model does not track is not one.
# ``carried_out_by`` names the proteins that carry a flux out or govern it: each a gene symbol, the protein's
# common name, and what it does in the step. A flux with none is a process nobody has pinned on a protein here.
OPTIONAL = ("leaves_body", "carried_out_by")


def reactions(text: str) -> dict[str, str]:
    """Each flux of an Antimony model: its name and rate expression."""
    antimony.clearPreviousLoads()
    if antimony.loadAntimonyString(text) < 0:
        raise ValueError(f"Antimony failed to load the model: {antimony.getLastError()}")
    module = antimony.getMainModuleName()
    return dict(zip(antimony.getReactionNames(module), antimony.getReactionRates(module)))


def fluxes_of(root, component_id: str) -> list[dict]:
    identifier = f"definition-{component_id}"
    return records.read(root, "definitions", identifier)["fluxes"] if records.versions(root, "definitions", identifier) else []


def check(fluxes: list[dict], needed: set[str], readable: set[str]) -> None:
    """Raise unless every flux in ``needed`` is defined in full and read through something in ``readable``."""
    defined = {flux["reaction"]: flux for flux in fluxes}
    problems = [f"flux {name} has no definition" for name in sorted(needed - defined.keys())]
    for name in sorted(needed & defined.keys()):
        empty = [field for field in FIELDS if not str(defined[name].get(field) or "").strip()]
        if empty:
            problems.append(f"the definition of flux {name} lacks {empty}")
        elif defined[name]["readable_as"] not in readable:
            problems.append(f"flux {name} is to be read as {defined[name]['readable_as']}, which the component neither writes nor reads")
    for name, flux in sorted(defined.items()):
        if "leaves_body" in flux and not (isinstance(flux["leaves_body"], str) and flux["leaves_body"].strip()):
            problems.append(f"flux {name} gives leaves_body as {flux['leaves_body']!r}; it names the substance carried out, such as 'copper'")
    if problems:
        raise ValueError("; ".join(problems))


def record(root, component_id: str, fluxes: list[dict]) -> dict:
    return records.append(root, "definitions", {
        "id": f"definition-{component_id}", "component": component_id,
        "fluxes": [{**{field: flux[field] for field in FIELDS}, **{field: flux[field] for field in OPTIONAL if flux.get(field)}}
                   for flux in fluxes], "created": datetime.date.today().isoformat()})


def define(root, component_id: str, fluxes: list[dict]) -> list[dict]:
    """Record the definitions of a component's fluxes, and make each flux readable.

    A flux whose ``readable_as`` is not yet something the component writes or reads gets an output
    of that name, computed from the flux's own rate expression. That is a new version of the
    component which changes nothing it already computed; this is checked.
    """
    from mech_vivarium.changes import _write_component

    component = records.read(root, "components", component_id)
    text = composite.model_text(root, component)
    rates = reactions(text)
    extra = sorted({flux["reaction"] for flux in fluxes} - rates.keys())
    if extra:
        raise ValueError(f"{component_id} has no flux named {extra}")
    have = {port["name"] for port in [*component["inputs"], *component["outputs"]]}
    wanted = [flux for flux in fluxes if flux["readable_as"] not in have]
    check(fluxes, set(rates), have | {flux["readable_as"] for flux in wanted})
    actions = []
    if wanted:
        # A model may already compute the quantity under that name without writing it; then it only needs writing.
        computed = model_ids(str(composite.model_path(root, component)))["readable"] if component["model"]["format"] == "antimony" else frozenset()
        lines = text.rstrip().splitlines()
        end = max(i for i, line in enumerate(lines) if line.strip() == "end")
        lines[end:end] = ["", "  // Fluxes made readable, so that a test can be made of each."] + [
            f"  {flux['readable_as']} := {rates[flux['reaction']]};" for flux in wanted if flux["readable_as"] not in computed]
        before = composite.run(root, composite.with_providers(root, [component]), duration=365.0, interval=10.0)["healthy"]
        new = _write_component(
            root, component, "\n".join(lines) + "\n",
            outputs=[*component["outputs"], *[{"name": flux["readable_as"], "units": flux["units"], "description": flux["meaning"]}
                                              for flux in wanted]],
            evidence=[*(component.get("evidence") or []),
                      f"Changed on {datetime.date.today().isoformat()}: fluxes made readable as "
                      f"{', '.join(flux['readable_as'] for flux in wanted)}. Nothing else changed."])
        after = composite.run(root, composite.with_providers(root, [new]), duration=365.0, interval=10.0)["healthy"]
        moved = {name: (before[name], after[name]) for name in before if abs(after[name] - before[name]) > 1e-9 * max(abs(before[name]), 1e-12)}
        if moved:
            raise ValueError(f"making fluxes readable changed what {records.ref(new)} computes: {moved}")
        actions.append({"wrote": "component", "ref": records.ref(new), "readable": [flux["readable_as"] for flux in wanted]})
    actions.append({"wrote": "definition", "ref": records.ref(record(root, component_id, fluxes))})
    return actions


def bring_along(root) -> list[dict]:
    """Give each undecided alternative its base's flux definitions and readable fluxes.

    An alternative written before its base's fluxes were made readable lacks those outputs, and
    adopting it would take them away. An alternative with a flux of its own that nobody has
    defined is reported and left as it is.
    """
    done = []
    for alternative in records.latest(root, "components"):
        base_id = alternative.get("alternative_to")
        if not base_id or alternative.get("adopted_as"):
            continue
        inherited = {flux["reaction"]: flux for flux in fluxes_of(root, base_id)}
        own = {flux["reaction"]: flux for flux in fluxes_of(root, alternative["id"])}
        rates = reactions(composite.model_text(root, alternative))
        undefined = sorted(set(rates) - inherited.keys() - own.keys())
        if not inherited or undefined:
            done.append({"left": alternative["id"], "why": f"fluxes with no definition: {undefined}" if undefined else "its base has no definitions"})
            continue
        fluxes = [own.get(name) or inherited[name] for name in rates]
        have = {port["name"] for port in [*alternative["inputs"], *alternative["outputs"]]}
        if own and all(flux["readable_as"] in have for flux in fluxes):
            continue
        done.extend({**action, "alternative": alternative["id"]} for action in define(root, alternative["id"], fluxes))
    return done


def name_proteins(root, component_id: str, by_reaction: dict) -> dict | None:
    """Record which proteins carry out fluxes of a component, as a new version of its definitions.

    ``by_reaction`` maps a flux to a list of ``{gene, name, role}``. Every flux named must have a
    definition already; the others keep what they have. Returns the new record, or None if nothing changes.
    This describes the model and does not change it, so no component gets a new version.
    """
    fluxes = fluxes_of(root, component_id)
    unknown = sorted(set(by_reaction) - {flux["reaction"] for flux in fluxes})
    if unknown:
        raise ValueError(f"{component_id} has no defined flux {unknown}")
    for reaction, proteins in by_reaction.items():
        for protein in proteins:
            if set(protein) != {"gene", "name", "role"} or not all(str(protein[key]).strip() for key in protein):
                raise ValueError(f"a protein is {{gene, name, role}}, all filled in; got {protein} for {reaction}")
    updated = [{**flux, "carried_out_by": by_reaction[flux["reaction"]]} if flux["reaction"] in by_reaction else flux for flux in fluxes]
    return record(root, component_id, updated) if updated != fluxes else None
