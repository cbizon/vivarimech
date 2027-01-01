"""Where things go on the library browser's diagrams.

Two layouts, both worked out when the page is built and both deterministic: the same library gives the same picture.

- ``system_layout``: the modules at the places ``modules.yaml`` gives them, intake on the left, routes out of the body
  at the right edge, the rail at the upper left.
- ``flux_layout``: the pools and fluxes of one module on a grid, placed so that as few fluxes as possible cross, with
  the labels then fitted where they cover nothing.

The page only draws what is given here, so what a reader sees can be tested (``overlaps``, ``struck``, ``tangles``).
"""

import copy
import functools
import json
import random
import textwrap

# A box, and the distance between neighbouring boxes on the grid, in the diagram's units (one unit is one pixel at
# full width). The gap between columns has to hold a label.
BOX_W, BOX_H, STEP_X, STEP_Y = 138, 44, 262, 132
LABEL_CHARS, CHAR_W, LINE_H = 19, 5.7, 12.5
TRIED = 10  # arrangements of equal crossings whose labels are fitted, at each size


def overlap(a, b, margin: float = 0) -> bool:
    """Whether two rectangles ``(x0, y0, x1, y1)`` cover common ground."""
    return a[0] < b[2] + margin and b[0] < a[2] + margin and a[1] < b[3] + margin and b[1] < a[3] + margin


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


@functools.lru_cache(maxsize=None)
def segments_cross(a, b, c, d) -> bool:
    """Whether segments a-b and c-d cross, or lie along each other. Sharing an end is not crossing."""
    if {a, b} & {c, d}:
        shared = ({a, b} & {c, d}).pop()
        p, q = (b if a == shared else a), (d if c == shared else c)
        return _cross(shared, p, q) == 0 and (p[0] - shared[0]) * (q[0] - shared[0]) + (p[1] - shared[1]) * (q[1] - shared[1]) > 0
    d1, d2, d3, d4 = _cross(c, d, a), _cross(c, d, b), _cross(a, b, c), _cross(a, b, d)
    return d1 * d2 < 0 and d3 * d4 < 0


@functools.lru_cache(maxsize=None)
def _covers(rect, a, b) -> bool:
    """Whether segment a-b passes through a rectangle."""
    if any(rect[0] < p[0] < rect[2] and rect[1] < p[1] < rect[3] for p in (a, b)):
        return True
    x0, y0, x1, y1 = rect
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return any(_cross(a, b, p) * _cross(a, b, q) < 0 and _cross(p, q, a) * _cross(p, q, b) < 0 for p, q in zip(corners, corners[1:] + corners[:1]))


@functools.lru_cache(maxsize=None)
def _through(cell, a, b) -> bool:
    """Whether the straight line between two grid cells passes over the box in a third."""
    x, y = cell[0] * STEP_X, cell[1] * STEP_Y
    at = lambda c: (c[0] * STEP_X, c[1] * STEP_Y)
    return _covers((x - BOX_W / 2 - 8, y - BOX_H / 2 - 8, x + BOX_W / 2 + 8, y + BOX_H / 2 + 8), at(a), at(b))


def tangles(cells: dict, pairs: list) -> int:
    """How many times fluxes cross, or run behind a box they do not end at (which reads as a link that is not there)."""
    lines = [(cells[a], cells[b]) for a, b in pairs]
    return (sum(segments_cross(*p, *q) for i, p in enumerate(lines) for q in lines[:i])
            + sum(_through(cell, a, b) for a, b in lines for cell in cells.values() if cell != a and cell != b))


def _cost(cells: dict, pairs: list, sides: dict, columns: int, rows: int) -> float:
    lines = [(cells[a], cells[b]) for a, b in pairs]
    cost = 40.0 * tangles(cells, pairs)
    for a, b in lines:
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        cost += dx + dy + (1.5 if dx and dy else 0) + (dx - 1) ** 2 * (dx > 1) + (dy - 1) ** 2 * (dy > 1)
    for node, side in sides.items():  # what comes in stands at the left, what leaves at the right
        x, y = cells[node]
        cost += 6 * {"left": x, "right": columns - 1 - x, "top": y, "bottom": rows - 1 - y}[side]
    return cost


def place_on_grid(nodes: list[str], pairs: list[tuple], sides: dict, starts: int = 20) -> list[dict]:
    """Ways to give each node a grid cell, ``{node: (column, row)}``, best first: those with the
    fewest ``tangles``.

    ``pairs`` are the joined nodes, each once. ``sides`` holds a node to an edge of the grid. The search moves or
    swaps one node at a time for as long as that helps, from several starting orders drawn with a fixed seed.
    """
    n = len(nodes)
    columns = min(5, max(2 if n > 1 else 1, len({s for s in sides.values() if s in ("left", "right")}) + (1 if n <= 4 else 2 if n <= 7 else 3)))
    rows = max(1, -(-n // columns) + (1 if n > 4 else 0))
    grid = [(x, y) for y in range(rows) for x in range(columns)]
    pick, found = random.Random(0), []
    for _ in range(starts):
        cells = dict(zip(nodes, pick.sample(grid, n)))
        cost, improved = _cost(cells, pairs, sides, columns, rows), True
        while improved:
            improved = False
            for node in nodes:
                here, choice = cells[node], None
                for cell in grid:
                    if cell == cells[node]:
                        continue
                    trial = {**cells, node: cell}
                    other = next((o for o, c in cells.items() if c == cell), None)
                    if other:
                        trial[other] = here
                    trial_cost = _cost(trial, pairs, sides, columns, rows)
                    if trial_cost < cost - 1e-9:
                        cost, choice = trial_cost, trial
                if choice:
                    cells, improved = choice, True
        found.append((tangles(cells, pairs), round(cost, 6), sorted(cells.items())))
    arrangements = []
    for crossed, _, items in sorted(found):
        if crossed > min(found)[0]:
            break
        used_x, used_y = sorted({c[0] for _, c in items}), sorted({c[1] for _, c in items})
        cells = {node: (used_x.index(x), used_y.index(y)) for node, (x, y) in items}
        if cells not in arrangements:
            arrangements.append(cells)
    return arrangements


def label_lines(text: str, chars: int = LABEL_CHARS) -> list[str]:
    return textwrap.wrap(text, chars) or [""]


def _edge_point(box, start, toward) -> tuple:
    """Where the line from a point inside a box to one outside leaves the box."""
    dx, dy = toward[0] - start[0], toward[1] - start[1]
    k = min(((box[2] if dx > 0 else box[0]) - start[0]) / dx if dx else 1e9, ((box[3] if dy > 0 else box[1]) - start[1]) / dy if dy else 1e9)
    return (start[0] + dx * k, start[1] + dy * k)


def flux_layout(nodes: list[dict], edges: list[dict]) -> dict:
    """Pools, stubs and fluxes with their places, in the smallest of a few sizes at which nothing covers anything else.

    ``nodes`` are ``{"id", "side"?}`` and ``edges`` ``{"id", "from", "to", "label", "extra"}``, where ``extra`` is how
    many lines are needed under the label (a value, genes). Returns ``{"nodes": {id: box}, "edges": {id: {"line": [p,
    q], "label": {"x", "y", "anchor", "lines", "box"}}}, "width", "height"}``. Fluxes between the same two nodes run
    side by side.
    """
    # The same fluxes are drawn on a module's page and on its component's: worked out once.
    return copy.deepcopy(_flux_layout(json.dumps([[{"id": n["id"], "side": n.get("side")} for n in nodes],
                                                  [{k: e[k] for k in ("id", "from", "to", "label", "extra")} for e in edges]])))


@functools.lru_cache(maxsize=None)
def _flux_layout(asked: str) -> dict:
    nodes, edges = json.loads(asked)
    pairs = sorted({tuple(sorted((e["from"], e["to"]))) for e in edges})
    arrangements = place_on_grid([node["id"] for node in nodes], pairs, {n["id"]: n["side"] for n in nodes if n.get("side")})
    sizes = sorted(((STEP_X * wide, STEP_Y * tall) for wide in (1, 1.12) for tall in (1, 1.15, 1.3, 1.5, 1.7)), key=lambda step: step[0] * step[1])
    drawn, faults = None, None
    for step in sizes:
        for cells in arrangements[:TRIED]:
            trial = _drawn(cells, pairs, edges, step)
            found = len(overlaps(trial)) + len(struck(trial))
            if drawn is None or found < faults:
                drawn, faults = trial, found
            if not faults:
                return drawn
    return drawn


def _drawn(cells: dict, pairs: list, edges: list[dict], step: tuple) -> dict:
    boxes = {i: (x * step[0], y * step[1], x * step[0] + BOX_W, y * step[1] + BOX_H) for i, (x, y) in cells.items()}
    bundles: dict[tuple, list] = {}
    for edge in edges:
        bundles.setdefault(tuple(sorted((edge["from"], edge["to"]))), []).append(edge)
    lines, shift = {}, {}
    for pair, bundle in bundles.items():
        a, b = (((boxes[i][0] + boxes[i][2]) / 2, (boxes[i][1] + boxes[i][3]) / 2) for i in pair)
        length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        normal = (-(b[1] - a[1]) / length, (b[0] - a[0]) / length)
        for index, edge in enumerate(sorted(bundle, key=lambda e: (e["from"], e["id"]))):
            off = (index - (len(bundle) - 1) / 2) * 16
            move = (normal[0] * off, normal[1] * off)
            here, there = (a[0] + move[0], a[1] + move[1]), (b[0] + move[0], b[1] + move[1])
            p, q = _edge_point(boxes[pair[0]], here, there), _edge_point(boxes[pair[1]], there, here)
            lines[edge["id"]] = (p, q) if edge["from"] == pair[0] else (q, p)
            shift[edge["id"]] = move
    chosen: dict[str, tuple] = {}
    def options(edge):
        """Places for a label along its flux: beside the line, on the side the flux was moved to first."""
        (ax, ay), (bx, by) = lines[edge["id"]]
        text = label_lines(edge["label"])
        w, h = max(map(len, [*text, "0.0000 → 0.0000"])) * CHAR_W, (len(text) + edge["extra"]) * LINE_H
        (mx, my), dx, dy = shift[edge["id"]], bx - ax, by - ay
        for t in (0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25, 0.75, 0.2, 0.8):
            x, y = ax + dx * t, ay + dy * t
            level, upright = [], []
            if abs(dx) > 1:  # above or below, far enough that the slope of the line clears the label's corners
                rise = 4 + abs(dy / dx) * w / 2
                level = [("middle", (x - w / 2, y - rise - h, x + w / 2, y - rise)), ("middle", (x - w / 2, y + rise, x + w / 2, y + rise + h))]
            if abs(dy) > 1:  # to the right or the left, likewise
                run = 7 + abs(dx / dy) * h / 2
                upright = [("start", (x + run, y - h / 2, x + run + w, y + h / 2)), ("end", (x - run - w, y - h / 2, x - run, y + h / 2))]
            yield from (level if my <= 0 else level[::-1]) if abs(dx) > abs(dy) else (upright if mx >= 0 else upright[::-1])
            yield from (upright if mx >= 0 else upright[::-1]) if abs(dx) > abs(dy) else (level if my <= 0 else level[::-1])
    choices = {edge["id"]: list(options(edge)) for edge in edges}
    through = {i: [sum(_covers(box, *line) for line in lines.values()) for _, box in places] for i, places in choices.items()}
    def settle(i: str) -> tuple:
        """The best place for one label with every other where it is now: covering nothing, then crossed by no flux."""
        others = [*boxes.values(), *(box for j, (_, _, box) in chosen.items() if j != i)]
        cost, place = min((10 * sum(overlap(box, other, 2) for other in others) + 6 * through[i][n] + 0.1 * n, n) for n, (_, box) in enumerate(choices[i]))
        return (cost, *choices[i][place])
    def room(edge): (ax, ay), (bx, by) = lines[edge["id"]]; return abs(ax - bx) + abs(ay - by), edge["id"]
    # The fluxes with least room choose first; then each may move as long as that helps.
    for _ in range(4):
        before = dict(chosen)
        for edge in sorted(edges, key=room):
            chosen[edge["id"]] = settle(edge["id"])
        if chosen == before:
            break
    labels = {}
    for edge in edges:
        _, anchor, box = chosen[edge["id"]]
        labels[edge["id"]] = {"x": (box[0] + box[2]) / 2 if anchor == "middle" else box[0] if anchor == "start" else box[2], "y": box[1] + LINE_H - 2.5,
                              "anchor": anchor, "lines": label_lines(edge["label"]), "box": box}
    everything = [*boxes.values(), *(label["box"] for label in labels.values())] + [(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])) for p, q in lines.values()]
    left, up = min(b[0] for b in everything), min(b[1] for b in everything)
    def moved(p): return (round(p[0] - left, 1), round(p[1] - up, 1))
    def moved_box(b): return (*moved(b[:2]), *moved(b[2:]))
    return {"nodes": {i: moved_box(b) for i, b in boxes.items()},
            "edges": {i: {"line": [moved(p) for p in line], "label": {**labels[i], "x": moved((labels[i]["x"], 0))[0], "y": moved((0, labels[i]["y"]))[1],
                                                                       "box": moved_box(labels[i]["box"])}} for i, line in lines.items()},
            "width": round(max(b[2] for b in everything) - left, 1), "height": round(max(b[3] for b in everything) - up, 1),
            "tangles": tangles(cells, pairs)}


def overlaps(drawn: dict) -> list[tuple]:
    """The boxes and labels of a drawn panel that cover each other: empty when everything can be read."""
    shapes = [*drawn["nodes"].items(), *((i, e["label"]["box"]) for i, e in drawn["edges"].items())]
    return [(a, b) for i, (a, box) in enumerate(shapes) for b, other in shapes[:i] if overlap(box, other, -0.5)]


def struck(drawn: dict) -> list[tuple]:
    """The labels a flux runs through: ``(label, flux)``."""
    return [(i, j) for i, e in drawn["edges"].items() for j, other in drawn["edges"].items()
            if _covers(tuple(e["label"]["box"]), tuple(other["line"][0]), tuple(other["line"][1]))]


def tile_layout(pool: str, incoming: list[dict], outgoing: list[dict]) -> dict:
    """One pool on its own, with what raises it on the left and what lowers it on the right."""
    reach, rows = 176, max(len(incoming), len(outgoing), 1)
    heights = [max([(len(label_lines(e["label"], 28)) + e["extra"]) * LINE_H for side in (incoming, outgoing) for e in side[r:r + 1]], default=0) for r in range(rows)]
    y, lines = 0.0, []
    for height in heights:
        y += height + 6
        lines.append(y)
        y += 6
    y = max(y, BOX_H)
    box = (reach, max(0, y / 2 - BOX_H / 2), reach + BOX_W, max(BOX_H, y / 2 + BOX_H / 2, lines[-1] + 6))
    box = (box[0], min(box[1], lines[0] - 6), box[2], box[3])
    edges = {}
    for side, x0, x1 in ((incoming, 0, reach), (outgoing, reach + BOX_W, 2 * reach + BOX_W)):
        for edge, at in zip(side, lines):
            text = label_lines(edge["label"], 28)
            top = at - 5 - (len(text) + edge["extra"]) * LINE_H
            edges[edge["id"]] = {"line": [(x0, at), (x1, at)], "label": {"x": (x0 + x1) / 2, "y": top + LINE_H - 2.5, "anchor": "middle", "lines": text,
                                                                           "box": (x0 + 4, top, x1 - 4, at - 5)}}
    return {"nodes": {pool: box}, "edges": edges, "width": 2 * reach + BOX_W, "height": y, "tangles": 0}


# --- the whole system ----------------------------------------------------------------------

GAP_X, GAP_Y, EDGE_W, ROW_H = 170, 104, 150, 46
RAIL_BOX = (12, 24, 300, 46)  # left, top, width, height of the first box; the rest follow below


def system_layout(modules: list[dict], rail: list[dict], flows: list[dict], acts: list[tuple]) -> dict:
    """The modules at their declared places, with the material that passes between them.

    - ``modules``: ``{"id", "at": [column, row], "rows", "holds"}``; ``holds`` is how many lines its box shows.
    - ``rail``: ``{"id"}`` in order. Its boxes stand at the upper left.
    - ``flows``: ``{"id", "from", "to"}``. ``from`` is None for intake and ``to`` None for a route out of the body.
    - ``acts``: ``(rail id, module id)`` pairs, or two rail ids.

    Columns run left to right the way material moves, rows top to bottom as declared. Between two columns a flux runs
    level; between two rows of a column it runs upright. A route out leaves to the right, or, from a module with
    another to the right of it, runs under everything to the right edge. Every line has its own track.
    """
    columns = sorted({m["at"][0] for m in modules})
    spans = {m["id"]: range(m["at"][1], m["at"][1] + m["rows"]) for m in modules}
    rows = sorted({r for span in spans.values() for r in span})
    by_id = {m["id"]: m for m in modules}
    def blocked(m): return any(o["at"][0] > m["at"][0] and set(spans[o["id"]]) & set(spans[m["id"]]) for o in modules)
    level: dict[str, list] = {}  # flows that meet each module on its left or right side
    for flow in flows:
        for end in {flow["from"], flow["to"]} - {None}:
            other = flow["to"] if end == flow["from"] else flow["from"]
            under = flow["to"] is None and blocked(by_id[end])
            upright = other is not None and by_id[other]["at"][0] == by_id[end]["at"][0]
            if not under and not upright:
                level.setdefault(end, []).append(flow)
    # Heights: a row is as tall as what its modules show and what meets them on the fuller side.
    height = {}
    for row in rows:
        need = [64 + 19 * m["holds"] for m in modules if m["rows"] == 1 and m["at"][1] == row]
        need += [ROW_H * max(sum(f["to"] is None for f in level.get(m["id"], [])), sum(f["to"] is not None for f in level.get(m["id"], []))) + 20
                 for m in modules if m["rows"] == 1 and m["at"][1] == row]
        height[row] = max([110, *need])
    top_of, y = {}, 24
    for row in rows:
        top_of[row] = y
        y += height[row] + GAP_Y
    rail_bottom = RAIL_BOX[1] + len(rail) * (RAIL_BOX[3] + 12) if rail else 0
    # A module in the first column starts below the rail.
    first = [m for m in modules if m["at"][0] == columns[0]]
    if rail and first:
        lack = rail_bottom + 40 - min(top_of[m["at"][1]] for m in first)
        if lack > 0:
            start = min(m["at"][1] for m in first)
            for row in rows:
                if row >= start:
                    top_of[row] += lack
    upright_most = max([1, *(sum(1 for f in flows if None not in (f["from"], f["to"]) and {f["from"], f["to"]} == {a["id"], b["id"]})
                             for a in modules for b in modules if a["id"] != b["id"] and a["at"][0] == b["at"][0])])
    width = {c: 236 if c == columns[0] and len(columns) > 1 else max(330, 128 * upright_most) for c in columns}
    left_of, x = {}, EDGE_W + 8
    for column in columns:
        left_of[column] = x
        x += width[column] + GAP_X
    right = x - GAP_X
    boxes = {m["id"]: (left_of[m["at"][0]], top_of[m["at"][1]], left_of[m["at"][0]] + width[m["at"][0]], top_of[spans[m["id"]][-1]] + height[spans[m["id"]][-1]])
             for m in modules}
    bottom = max(b[3] for b in boxes.values())
    rail_boxes = {r["id"]: (RAIL_BOX[0], RAIL_BOX[1] + i * (RAIL_BOX[3] + 12), RAIL_BOX[0] + RAIL_BOX[2], RAIL_BOX[1] + i * (RAIL_BOX[3] + 12) + RAIL_BOX[3])
                  for i, r in enumerate(rail)}

    placed = {}
    edge_x = right + 62  # where a route out ends and its name starts
    def spread(count, low, high): return [low + (high - low) * (i + 0.5) / count for i in range(count)]
    for m in modules:
        box = boxes[m["id"]]
        intake = [f for f in flows if f["from"] is None and f["to"] == m["id"]]
        for flow, at in zip(intake, spread(len(intake), box[1], box[3])):
            placed[flow["id"]] = {"points": [(8, at), (box[0], at)], "label_at": {"x": 8, "y": at - 6, "anchor": "start", "width": EDGE_W - 12}}
        leaving = [f for f in flows if f["to"] is None and f["from"] == m["id"]]
        if not blocked(m):
            for flow, at in zip(leaving, spread(len(leaving), box[1], box[3])):
                placed[flow["id"]] = {"points": [(box[2], at), (edge_x, at)], "label_at": {"x": edge_x + 8, "y": at, "anchor": "start", "width": EDGE_W + 20, "beside": True}}
        else:  # under everything: the flux furthest left takes the lowest track, so that none cross
            for index, (flow, at) in enumerate(zip(leaving, spread(len(leaving), box[0], box[2]))):
                track = bottom + 34 + (len(leaving) - 1 - index) * ROW_H
                placed[flow["id"]] = {"points": [(at, box[3]), (at, track), (edge_x, track)],
                                      "label_at": {"x": edge_x + 8, "y": track, "anchor": "start", "width": EDGE_W + 20, "beside": True}}
    for a in modules:
        for b in modules:
            between = [f for f in flows if None not in (f["from"], f["to"]) and {f["from"], f["to"]} == {a["id"], b["id"]}]
            if not between or modules.index(a) > modules.index(b):
                continue
            one, two = boxes[a["id"]], boxes[b["id"]]
            if a["at"][0] == b["at"][0]:
                upper, lower = (one, two) if one[1] < two[1] else (two, one)
                for flow, at in zip(between, spread(len(between), upper[0], upper[2])):
                    ends = [(at, upper[3]), (at, lower[1])]
                    down = boxes[flow["from"]] == upper
                    placed[flow["id"]] = {"points": ends if down else ends[::-1], "label_at": {"x": at + 7, "y": (upper[3] + lower[1]) / 2, "anchor": "start", "width": (upper[2] - upper[0]) / len(between) - 12, "beside": True}}
            else:
                near, far = (one, two) if one[0] < two[0] else (two, one)
                low, high = max(near[1], far[1]), min(near[3], far[3])
                clear = low + (len(rail) * 13 + 4 if rail else 0)  # the rail's lines come in along the top of this side
                for flow, at in zip(between, spread(len(between), min(clear, high - ROW_H * len(between)), high)):
                    ends = [(near[2], at), (far[0], at)]
                    rightward = boxes[flow["from"]] == near
                    placed[flow["id"]] = {"points": ends if rightward else ends[::-1], "label_at": {"x": (near[2] + far[0]) / 2, "y": at - 6, "anchor": "middle", "width": far[0] - near[2] - 16}}

    # What the rail acts on. A line to the first column goes round the rail's left side and under it; the others go
    # down the channel beside the first column, the upper box on the outer track, so that none cross.
    lines = []
    order = {r["id"]: i for i, r in enumerate(rail)}
    channel = (left_of[columns[1]] if len(columns) > 1 else right + GAP_X) - 14
    for source, target in acts:
        box = rail_boxes[source]
        if target in rail_boxes:
            other = rail_boxes[target]
            points = [(box[2] - 40, box[3]), (box[2] - 40, other[1])] if other[1] > box[1] else [(box[2] - 40, box[1]), (box[2] - 40, other[3])]
        elif by_id[target]["at"][0] == columns[0]:
            aim, under = boxes[target], rail_bottom + 8 + 6 * order[source]
            points = [(box[0], box[1] + 23), (box[0] - 8 + 2 * order[source], box[1] + 23), (box[0] - 8 + 2 * order[source], under), (aim[0] + 60 + 30 * order[source], under), (aim[0] + 60 + 30 * order[source], aim[1])]
        else:
            aim = boxes[target]
            if aim[1] <= box[1] + 23 <= aim[3]:
                points = [(box[2], box[1] + 15), (aim[0], box[1] + 15)]
            else:
                track, at = channel - 13 * order[source], aim[1] + 12 + 13 * order[source]
                points = [(box[2], box[1] + 31), (track, box[1] + 31), (track, at), (aim[0], at)]
        lines.append({"from": source, "to": target, "points": points})
    reach = max([bottom, *(p[1] for f in placed.values() for p in f["points"])])
    return {"modules": boxes, "rail": rail_boxes, "flows": placed, "acts": lines, "width": edge_x + EDGE_W + 40, "height": reach + 30}
