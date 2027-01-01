"""The model as modules: which part of the body each component belongs to, and what passes between them.

Membership is declared once, in ``library/modules.yaml``. Everything else here is worked out from the records:
which fluxes cross from one module to another, what substance each pool holds, which genes the equations read,
and which module any record of the library belongs with. Nothing is guessed from a name.

A library with no ``modules.yaml`` is one module holding every component.
"""

import re
from pathlib import Path

import yaml

from mech_vivarium import composite, layout, records

FILE = "modules.yaml"
SEVERAL, NONE = "several", "none"  # homes of records that bear on more than one module, or on none
_NAME = re.compile(r"[A-Za-z_]\w*")


def names_in(expression: str) -> set[str]:
    return set(_NAME.findall(expression))


# --- membership ------------------------------------------------------------------

def read_mapping(root) -> dict | None:
    path = Path(root) / FILE
    return yaml.safe_load(path.read_text()) if path.exists() else None


def system(root, model_id: str) -> list[dict]:
    """The components of the coupled system a model belongs to.

    A model runs with whatever its components read from. Another model that lists one of those is part of the same
    system, and so is what that one runs with: copper reads body zinc and zinc reads plasma copper, so neither runs
    apart. A model that only reads from this one (the mouse iron model reads ferroxidase) is not part of it.
    """
    models = records.latest(root, "models")
    components = composite.with_providers(root, [records.read(root, "components", i) for i in records.read(root, "models", model_id)["components"]])
    while True:
        have = {component["id"] for component in components}
        joined = [m for m in models if have & set(m["components"]) and not set(m["components"]) <= have]
        if not joined:
            return components
        extra = [i for i in joined[0]["components"] if i not in have]
        components = composite.with_providers(root, components + [records.read(root, "components", i) for i in extra])


def placement(root, components: list[dict]) -> dict:
    """The modules and the rail of a system: ``{"modules": [...], "rail": [...], "genes": {...}}``.

    Each entry lists the components of the system it holds, in the order declared; one that holds none is left out.
    Raises unless every component is declared exactly once.
    """
    mapping = read_mapping(root)
    ids = [component["id"] for component in components]
    if mapping is None:
        return {"modules": [{"id": "model", "name": "The model", "at": [0, 0], "rows": 1, "components": ids}], "rail": [], "genes": {}}
    entries = [*mapping["modules"], *mapping["rail"]]
    declared = [i for entry in entries for i in entry["components"]]
    twice = sorted({i for i in declared if declared.count(i) > 1})
    unplaced = sorted(set(ids) - set(declared))
    unknown = sorted(i for i in set(declared) if not records.versions(root, "components", i))
    problems = [text for text, found in ((f"in more than one module: {twice}", twice), (f"in no module: {unplaced}", unplaced),
                                         (f"not in the library: {unknown}", unknown)) if found]
    if problems:
        raise ValueError(f"{Path(root) / FILE}: components {'; '.join(problems)}")
    def held(entry): return {**entry, "components": [i for i in entry["components"] if i in ids]}
    return {"modules": [{"rows": 1, **held(m)} for m in mapping["modules"] if held(m)["components"]],
            "rail": [held(r) for r in mapping["rail"] if held(r)["components"]], "genes": mapping["genes"]}


def every_module(root, placed: dict) -> dict:
    """Component id -> module id, for every component of the library: the system's, those of other systems, and each
    alternative with the component it is an alternative to."""
    mapping = read_mapping(root) or placed
    of = {i: entry["id"] for source in (mapping, placed) for entry in [*source["modules"], *source["rail"]] for i in entry["components"]}
    for component in records.latest(root, "components"):
        base = component.get("alternative_to")
        if base in of:
            of[component["id"]] = of[base]
    return of


# --- what passes between modules -----------------------------------------------------

def leaves(expression: str, rules: dict) -> set[str]:
    """The names an expression comes down to once every rule in it is written out."""
    found, seen, queue = set(), set(), list(names_in(expression))
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        if name in rules:
            queue.extend(names_in(rules[name]))
        else:
            found.add(name)
    return found


def _half(reaction: dict) -> str | None:
    """Which side of a flux is outside its component: ``in`` if it has no source there, ``out`` if no destination."""
    return "in" if not reaction["reactants"] else "out" if not reaction["products"] else None


def crossings(components: list[dict], structures: dict, fluxes: dict, module_of: dict) -> list[dict]:
    """Fluxes that carry material from one module to another.

    A flux crosses when a component of another module reads the amount it carries, and the flux has one end outside
    its own component. The other module may hold the matching half as a flux of its own, which is nothing but what
    the first writes (and pools it is drawn from); those halves are the flux's ``mirrors``. If it has none, ``into``
    names the fluxes there whose rate the amount goes into. A flux that ends in a pool which only adds up what has
    left (as a tracer's does) crosses too, when the other module holds its matching half.
    """
    found = []
    outputs = {c["id"]: {port["name"] for port in c["outputs"]} for c in components}
    for a in components:
        for reaction in structures[a["id"]]["reactions"]:
            flux, half = fluxes.get(a["id"], {}).get(reaction["id"]), _half(reaction)
            if not flux or flux.get("leaves_body") or flux["readable_as"] not in outputs[a["id"]]:
                continue
            for b in components:
                if module_of[b["id"]] == module_of[a["id"]] or flux["readable_as"] not in {p["name"] for p in b["inputs"]}:
                    continue
                there = structures[b["id"]]
                pools, inputs = {s["id"] for s in there["species"]}, set(there["inputs"])
                mirrors, into = [], []
                for other in there["reactions"]:
                    if fluxes.get(b["id"], {}).get(other["id"], {}).get("leaves_body"):
                        continue
                    reads = leaves(other["rate"], there["rules"])
                    written = reads & inputs & outputs[a["id"]]
                    nothing_else = bool(written) and reads <= pools | written
                    if half == "in" and _half(other) == "out" and nothing_else:
                        mirrors.append(other["id"])  # drawn from a pool there, at a rate this component sets
                    elif half != "in" and _half(other) == "in" and flux["readable_as"] in reads:
                        (mirrors if nothing_else else into).append(other["id"])
                if half is None and not mirrors:
                    continue
                source, target = (b, a) if half == "in" else (a, b)
                found.append({"component": a["id"], "reaction": reaction["id"], "other": b["id"], "mirrors": mirrors, "into": into,
                              "from": module_of[source["id"]], "to": module_of[target["id"]]})
    return found


def substances(components: list[dict], structures: dict, fluxes: dict, crossed: list[dict]) -> dict:
    """What each pool holds: ``{pool: "copper"}``.

    A flux that leaves the body names what it carries out (``leaves_body``). Every pool joined to it by fluxes,
    within a component or across a crossing, holds the same. A pool joined to none (a protein, a mass of cells, a
    signal) is not listed.
    """
    joined: dict[str, set] = {}
    named: dict[str, set] = {}
    def join(*pools):
        for pool in pools:
            joined.setdefault(pool, set()).update(pools)
    for component in components:
        for reaction in structures[component["id"]]["reactions"]:
            pools = [*reaction["reactants"], *reaction["products"]]
            join(*pools)
            carried = fluxes.get(component["id"], {}).get(reaction["id"], {}).get("leaves_body")
            if carried:
                named.setdefault(pools[0], set()).add(carried)
    ends = {(c["id"], r["id"]): [*r["reactants"], *r["products"]] for c in components for r in structures[c["id"]]["reactions"]}
    for crossing in crossed:
        for mirror in crossing["mirrors"]:
            join(*ends[crossing["component"], crossing["reaction"]], *ends[crossing["other"], mirror])
    found: dict[str, str] = {}
    for start in named:
        group, queue = set(), [start]
        while queue:
            pool = queue.pop()
            if pool not in group:
                group.add(pool)
                queue.extend(joined[pool])
        carried = set().union(*(named.get(pool, set()) for pool in group))
        if len(carried) > 1:
            raise ValueError(f"pools joined by fluxes are said to carry different substances {sorted(carried)}: {sorted(group)}")
        found.update(dict.fromkeys(group, carried.pop()))
    return found


def is_tracer(substance: str | None) -> bool:
    return bool(substance) and substance.startswith("labelled ")


def values_between(components: list[dict], module_of: dict, crossed: list[dict], fluxes: dict) -> list[dict]:
    """Values one module (or the rail) writes and another reads, other than the amounts carried by crossing fluxes."""
    carried = {(c["component"], fluxes[c["component"]][c["reaction"]]["readable_as"], c["other"]) for c in crossed}
    found = []
    for a in components:
        for port in a["outputs"]:
            for b in components:
                if module_of[a["id"]] != module_of[b["id"]] and port["name"] in {p["name"] for p in b["inputs"]} \
                        and (a["id"], port["name"], b["id"]) not in carried:
                    found.append({"name": port["name"], "writer": a["id"], "reader": b["id"], "from": module_of[a["id"]], "to": module_of[b["id"]]})
    return found


def read_at(components: list[dict], structures: dict, fluxes: dict, observable: str) -> dict:
    """Where on the diagrams a reading of ``observable`` is taken: ``{"pools": [[component, pool]], "fluxes": [[component, reaction]]}``.

    A concentration is computed from what pools hold, and a daily amount from a rate. The name is followed through
    the rules that define it, into the component that writes a value another reads, until it comes to a pool or to a
    flux: a flux a test reads by that name, or, for a rate written per day, the fluxes out of the body whose equations
    are written in terms of it (urinary copper in a day is read at the fluxes into urine). Parameters end the search.
    """
    by_id = {component["id"]: component for component in components}
    writer = {port["name"]: component["id"] for component in components for port in component["outputs"]}
    units = {port["name"]: port["units"] for component in components for port in component["outputs"]}
    pools, carried, seen = [], [], set()
    queue = [(writer[observable], observable)] if observable in writer else []
    while queue:
        component_id, name = queue.pop(0)
        if (component_id, name) in seen:
            continue
        seen.add((component_id, name))
        here, defined = structures[component_id], fluxes.get(component_id, {})
        if name in {species["id"] for species in here["species"]}:
            pools.append([component_id, name])
            continue
        if name not in here["rules"]:
            if name in {port["name"] for port in by_id[component_id]["inputs"]} and writer.get(name, component_id) != component_id:
                queue.append((writer[name], name))
            continue
        reactions = [reaction["id"] for reaction in here["reactions"] if defined.get(reaction["id"], {}).get("readable_as") == name]
        if not reactions and units.get(name, "").endswith("/day"):
            reactions = [reaction["id"] for reaction in here["reactions"] if name in names_in(reaction["rate"])
                         and defined.get(reaction["id"], {}).get("leaves_body") and not is_tracer(defined[reaction["id"]]["leaves_body"])]
        if reactions:
            carried.extend([component_id, reaction] for reaction in reactions)
        else:
            queue.extend((component_id, part) for part in sorted(names_in(here["rules"][name])))
    return {"pools": pools, "fluxes": carried}


# --- genes -----------------------------------------------------------------------------

def gene_dials(components: list[dict], structures: dict, genes: dict, rail: set[str]) -> dict:
    """For each flux, the genes its equation reads, named on it or not: ``{component: {flux: {gene: [quantity]}}}``.

    A gene is read where something that stands for it (``genes`` in the mapping) is in the flux's rate, once rules are
    written out. An input that a rail component writes is followed into that component, pools included, because all
    the rail does is set factors: the ceruloplasmin gene reaches ceruloplasmin loading that way. A gene named on a
    flux and missing here is only named: changing it changes nothing.
    """
    writer = {port["name"]: c for c in components if c["id"] in rail for port in c["outputs"]}
    def behind(name: str, seen: set) -> set[str]:
        """Every name a value written in the rail depends on."""
        if name in seen or name not in writer:
            return set()
        seen.add(name)
        there = structures[writer[name]["id"]]
        found, queue = set(), [name]
        pools = {s["id"] for s in there["species"]}
        while queue:
            for part in leaves(queue.pop(), there["rules"]) - found:
                found.add(part)
                if part in pools:
                    queue.extend(r["rate"] for r in there["reactions"] if part in (*r["reactants"], *r["products"]))
        return found.union(*(behind(part, seen) for part in found & set(there["inputs"])))
    result: dict[str, dict] = {}
    for component in components:
        here = structures[component["id"]]
        for reaction in here["reactions"]:
            reads = leaves(reaction["rate"], here["rules"])
            reads = reads.union(*(behind(name, set()) for name in reads & set(here["inputs"])))
            read = {gene: sorted(reads & set(quantities)) for gene, quantities in genes.items() if reads & set(quantities)}
            if read:
                result.setdefault(component["id"], {})[reaction["id"]] = read
    return result


# --- which module a record belongs with --------------------------------------------------

def homes(root, module_of: dict, matched: dict) -> dict:
    """Where each live record is listed: ``{record id: [module, component]}``, exactly one place each, so that the
    counts of the groups add up to the whole.

    ``component`` is None for a record that bears on several components of the module. The module is ``several`` for
    one that bears on more than one module and ``none`` for one that bears on no component. ``matched`` gives, for a
    passage or a claim nobody has tested, the components its context matches (``queue.bears_on``).
    """
    latest = {kind: {r["id"]: r for r in records.latest(root, kind)} for kind in
              ("components", "tests", "claims", "passages", "assumptions", "citations", "differences", "predictions", "resolutions",
               "changes", "requests", "work", "definitions", "comparisons", "needs")}
    base = {i: c.get("alternative_to") or i for i, c in latest["components"].items()}
    writers: dict[str, set] = {}
    for component in latest["components"].values():
        for port in component["outputs"]:
            writers.setdefault(port["name"], set()).add(component["id"])

    def together(places) -> list:
        places = {tuple(p) for p in places if p[0] != NONE}
        if not places:
            return [NONE, None]
        if len(places) == 1:
            return list(places.pop())
        inside = {p[0] for p in places}
        return [inside.pop(), None] if len(inside) == 1 else [SEVERAL, None]

    def at(component_id: str) -> list:
        return [module_of[component_id], base[component_id]] if component_id in module_of else [NONE, None]

    def writing(observable: str, among=None) -> list:
        return together(at(i) for i in writers.get(observable, ()) if among is None or i in among)

    found: dict[str, list] = {i: at(i) for i in latest["components"]}
    by_claim: dict[str, list] = {}
    for i, test in latest["tests"].items():
        ran = {r.rpartition("@v")[0] for r in test["compares"]["model"]}
        found[i] = writing(test["prediction"]["observable"], ran) if test["prediction"] else [NONE, None]
        by_claim.setdefault(test["compares"]["claim"].rpartition("@v")[0], []).append(found[i])
    for i, claim in latest["claims"].items():
        found[i] = together(by_claim[i]) if i in by_claim else together(at(c) for c in matched.get(i, ()))
    for i, test in latest["tests"].items():  # one that could not be run goes with its claim's other tests, if any
        if not test["prediction"]:
            found[i] = found[test["compares"]["claim"].rpartition("@v")[0]]
    drawn: dict[str, list] = {}
    for i, claim in latest["claims"].items():
        if claim.get("passage"):
            drawn.setdefault(claim["passage"].rpartition("@v")[0], []).append(found[i])
    for i in latest["passages"]:
        found[i] = together(drawn[i]) if i in drawn else together(at(c) for c in matched.get(i, ()))
    invoked: dict[str, list] = {}
    for i, test in latest["tests"].items():
        for assumption_id in test["assumptions"]:
            invoked.setdefault(assumption_id, []).append(found[i])
    for i, assumption in latest["assumptions"].items():
        parameter = assumption.get("parameter")
        about = [parameter["component"]] if parameter else assumption["applies_to"]
        found[i] = together(at(c) for c in about) if about else together(invoked.get(i, ()))
    def place(record_id: str) -> list:
        return found.get(record_id, [NONE, None])
    for i, resolution in latest["resolutions"].items():
        found[i] = together(place(t.rpartition("@v")[0]) for t in resolution["tests"])
    for i, change in latest["changes"].items():
        found[i] = together(place(r.rpartition("@v")[0]) for r in change["new_versions"])
    for i, prediction in latest["predictions"].items():
        found[i] = together(at(r["component"]) if r.get("parameter") else writing(r["observable"], module_of) for r in prediction["readings"])
    for i, definition in latest["definitions"].items():
        found[i] = at(definition["component"])
    for i, comparison in latest["comparisons"].items():
        found[i] = place(comparison["base"].rpartition("@v")[0])
    for i, need in latest["needs"].items():
        found[i] = together(place(c) for c in need["claims"])
    for kind in ("citations", "differences"):
        for i, record in latest[kind].items():
            found[i] = place(record["target"]["id"])
    for i, request in latest["requests"].items():
        found[i] = place(request["for"].rpartition("@v")[0])
    for i, work in latest["work"].items():
        found[i] = place(work["item"]["target"].rpartition("@v")[0])
    return found


# --- drawing a module --------------------------------------------------------------------

def _side(module: dict, other: dict) -> str:
    """Where a neighbouring module stands, seen from this one."""
    (x, y), (ox, oy) = module["at"], other["at"]
    return "left" if ox < x else "right" if ox > x else "top" if oy < y else "bottom"


def panels(components: list[dict], structures: dict, fluxes: dict, crossed: list[dict], held: dict, places: dict, home: str | None) -> list[dict]:
    """The diagram of some components: a module, one entry of the rail, or one component alone.

    Each set of pools joined by fluxes is one panel; a pool joined to no other is a tile. ``kind`` is ``mass`` for a
    panel of a substance, ``tracer`` for a labelled dose and ``other`` for proteins, cells and signals. ``places`` is
    module id -> its entry in the mapping and ``home`` the module drawn, for setting neighbours on the right side; a
    component outside the system has neither, and its fluxes simply come from and go to outside it.
    """
    nodes, edges = {}, []
    out_of = {(c["component"], c["reaction"]): c for c in crossed}
    mirror = {(c["other"], m): c for c in reversed(crossed) for m in c["mirrors"]}
    into: dict[tuple, list] = {}
    for crossing in crossed:
        for reaction in crossing["into"]:
            into.setdefault((crossing["other"], reaction), []).append(crossing)

    def stub(module_id: str, substance) -> str:
        node = f"module:{module_id}:{substance}"
        nodes[node] = {"id": node, "kind": "module", "module": module_id, "label": places[module_id]["name"], "side": _side(places[home], places[module_id])}
        return node

    for component in components:
        here = structures[component["id"]]
        for species in here["species"]:
            nodes[species["id"]] = {"id": species["id"], "kind": "pool", "component": component["id"], "compartment": species["compartment"],
                                    "substance": held.get(species["id"])}
        for reaction in here["reactions"]:
            key = (component["id"], reaction["id"])
            flux = fluxes.get(key[0], {}).get(key[1], {})
            ends = [*reaction["reactants"], *reaction["products"]]
            substance = held.get(ends[0])
            edge = {"id": "|".join(key), "component": key[0], "reaction": key[1], "substance": substance, "label": flux.get("label") or key[1].replace("_", " "),
                    "from": (reaction["reactants"] or [None])[0], "to": (reaction["products"] or [None])[0]}
            crossing = (out_of.get(key) or mirror.get(key)) if home else None
            for end, side, text in (("from", "left", flux.get("from")), ("to", "right", flux.get("to"))):
                if edge[end] is not None:
                    continue
                if crossing:
                    neighbour = crossing["from"] if crossing["from"] != home else crossing["to"]
                    edge[end] = stub(neighbour, substance)
                elif substance:
                    kind = "in" if end == "from" else "out"
                    edge[end] = f"{kind}:{substance}:{text or key[1]}"
                    nodes[edge[end]] = {"id": edge[end], "kind": kind, "label": text or "outside", "side": side}
                    for passed in into.get(key, ()) if home else ():
                        arriving = fluxes[passed["component"]][passed["reaction"]]
                        edges.append({"id": f"{passed['component']}|{passed['reaction']}", "component": passed["component"], "reaction": passed["reaction"],
                                      "substance": substance, "label": arriving["label"], "from": stub(passed["from"], substance), "to": edge[end]})
            edges.append(edge)

    joined = {i: {i} for i in nodes}
    for edge in edges:
        if edge["from"] and edge["to"] and joined[edge["from"]] is not joined[edge["to"]]:
            merged = joined[edge["from"]] | joined[edge["to"]]
            for i in merged:
                joined[i] = merged
    drawn, done = [], set()
    for i in nodes:
        if i in done:
            continue
        group = joined[i]
        done |= group
        mine = [e for e in edges if e["from"] in group or e["to"] in group]
        needs = [{**e, "extra": 2} for e in mine]
        inside = [nodes[j] for j in nodes if j in group]
        substance = next((n["substance"] for n in inside if n.get("substance")), None)
        if len(group) == 1:
            place = layout.tile_layout(i, [e for e in needs if e["to"] == i], [e for e in needs if e["from"] == i])
        else:
            # Without a substance (a protein) the ends outside are not nodes: such a flux is given a node to end at.
            for e in needs:
                for end, side in (("from", "left"), ("to", "right")):
                    if e[end] is None:
                        e[end] = f"{end}:{e['id']}"
                        inside.append({"id": e[end], "kind": "in" if end == "from" else "out", "label": "outside", "side": side})
            place = layout.flux_layout(inside, needs)
        drawn.append({"kind": "tracer" if is_tracer(substance) else "mass" if substance else "other", "substance": substance, "tile": len(group) == 1,
                      "nodes": [{**n, "box": place["nodes"][n["id"]]} for n in inside], "width": place["width"], "height": place["height"],
                      "tangles": place["tangles"],
                      "edges": [{**{k: e[k] for k in ("id", "component", "reaction", "substance", "from", "to")}, **place["edges"][e["id"]]} for e in needs]})
    order = {"mass": 0, "other": 1, "tracer": 2}
    return sorted(drawn, key=lambda p: (order[p["kind"]], p["tile"], -len(p["nodes"])))
