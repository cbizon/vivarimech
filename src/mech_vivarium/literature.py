"""What the model is built on, and where it differs from what is published.

A citation ties one thing in the library to a passage quoted from a paper and says how the
passage bears on it. The thing is a component (or one parameter, pool, flux, input or output of
it), an assumption, or a decision: a resolution or an accepted change. The quote is checked
against the paper's abstract or open full text as fetched, and nothing is written for a quote
that is not there word for word, so a citation never rests on what someone remembers a paper
saying. A row of a table is quoted as ``tables`` prints it (see ``in_paper``).

A difference gathers citations that report something other than what the model has: another
value, another structure, or something the model does not have at all. It is about how the model
is built. A test that disagrees is about what the model predicts; that is a conflict, and it is
recorded elsewhere.

How a passage bears on its target:

- ``basis``: the model took this from the passage. Tests of claims drawn from the same passage
  then agree by construction and are not independent evidence.
- ``supports``: written without the passage, and the passage agrees.
- ``differs``: the passage reports something else. Every such citation belongs to a difference.
- ``context``: bears on it without settling it either way: another species, an indirect measure.
"""
import unicodedata
import shutil
import subprocess
import datetime
import fcntl
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from mech_vivarium import composite, passages, pubmed, readings, records
from mech_vivarium.roadrunner_process import model_ids

RELATIONS = ("basis", "supports", "differs", "context")
TARGET_KINDS = ("components", "assumptions", "resolutions", "changes", "predictions", "conditions", "phenotypes", "expectations")
PARTS = ("parameter", "pool", "flux", "input", "output")
DIFFERENCE_KINDS = ("value", "structure", "missing")
STANDINGS = ("open", "explained", "changed")
SOURCES = ("HUMAN_CLINICAL", "MODEL_ORGANISM", "IN_VITRO", "COMPUTATIONAL", "OTHER")
HUMAN = {"id": "NCBITaxon:9606", "label": "Homo sapiens"}
WHERE = {"abstract": "PubMed abstract", "fulltext": "PMC full text"}


# --- reading papers ----------------------------------------------------------

def _cache(root) -> Path:
    directory = Path(root).resolve().parent / "data-cache" / "literature"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _politely(root, call):
    """Make one request to NCBI, with every process that reads papers taking its turn.

    Several readers may run at once. NCBI allows three requests a second in all, so each waits
    for a lock that the others share and leaves a gap behind it.
    """
    with open(_cache(root) / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return call()
        finally:
            time.sleep(0.4)
            fcntl.flock(lock, fcntl.LOCK_UN)


def search(root, query: str, limit: int = 10) -> list[dict]:
    """Papers matching a PubMed query, most relevant first: pmid, year, journal, title, whether it has an abstract."""
    found = _politely(root, lambda: pubmed.search(query, limit))
    if not found["pmids"]:
        return []
    xml = _politely(root, lambda: pubmed._get("efetch.fcgi", id=",".join(found["pmids"]), retmode="xml"))
    papers = []
    for article in ET.fromstring(xml).iter("PubmedArticle"):
        pmid = article.findtext(".//PMID")
        title = "".join(article.find(".//ArticleTitle").itertext()).strip()
        abstract = " ".join(" ".join("".join(part.itertext()).strip() for part in article.iter("AbstractText")).split())
        year = article.findtext(".//JournalIssue/PubDate/Year") or (article.findtext(".//JournalIssue/PubDate/MedlineDate") or "")[:4]
        _store(root, pmid, "abstract", {"title": title, "text": abstract})
        papers.append({"pmid": pmid, "year": year, "journal": article.findtext(".//Journal/ISOAbbreviation") or "",
                       "title": title, "has_abstract": bool(abstract)})
    return papers


def _store(root, pmid: str, where: str, paper: dict) -> dict:
    (_cache(root) / f"{pmid}.{where}.json").write_text(json.dumps(paper))
    return paper


def paper(root, pmid: str, where: str = "abstract") -> dict:
    """A paper's title and text: its abstract, or its open full text rendered as lines.

    ``where`` is ``abstract`` or ``fulltext``. Raises ``LookupError`` if PubMed has no abstract
    for it, or PubMed Central serves no full text. What is fetched is kept, so a quote is
    checked against the same text its finder read.
    """
    if where not in WHERE:
        raise ValueError(f"where must be one of {sorted(WHERE)}, got {where!r}")
    pmid = str(pmid).removeprefix("PMID:")
    kept = _cache(root) / f"{pmid}.{where}.json"
    if kept.exists():
        found = json.loads(kept.read_text())
    elif where == "abstract":
        articles = _politely(root, lambda: pubmed.fetch([pmid]))
        if not articles:
            raise LookupError(f"PubMed has no article {pmid}")
        found = _store(root, pmid, where, {"title": articles[0]["title"], "text": articles[0]["abstract"]})
    else:
        title = paper(root, pmid)["title"]
        pmcid = _politely(root, lambda: pubmed.pmc_id(pmid))
        text = pubmed.render_fulltext(_politely(root, lambda: pubmed._get_from("pmc", "efetch.fcgi", id=pmcid, retmode="xml")),
                                      limit=5_000_000) if pmcid else None
        found = _store(root, pmid, where, {"title": title, "text": text or "", "pmcid": pmcid})
    if not found["text"]:
        raise LookupError(f"PMID:{pmid} has no {'abstract in PubMed' if where == 'abstract' else 'open full text in PubMed Central'}")
    return found


def _title(root, pmid: str) -> str:
    """A paper's title in PubMed, also for the older papers that have no abstract there."""
    kept = _cache(root) / f"{pmid}.abstract.json"
    if kept.exists():
        return json.loads(kept.read_text())["title"]
    articles = _politely(root, lambda: pubmed.fetch([pmid]))
    if not articles:
        raise LookupError(f"PubMed has no article {pmid}")
    return _store(root, pmid, "abstract", {"title": articles[0]["title"], "text": articles[0]["abstract"]})["title"]


def add_from_bibliography(root, bibliography: Path, papers: Path) -> list[dict]:
    """Keep the full text of every paper in a BibTeX file whose PDF is found under ``papers``.

    This is for a reference manager that exports a label as a ``.bib`` file and keeps PDFs in a synced folder, named
    ``<First author> et al. <year> - <title>.pdf``. An entry gives its PMID if it has one; otherwise PubMed is asked
    for the paper by its title. Each file still has to pass the title check of ``add_fulltext``. Returns one line per
    entry saying what was kept or why not.
    """
    done = []
    # File names as the file system gives them can spell an accented letter in two code points; compare in one form.
    on_disk = [(unicodedata.normalize("NFC", file.name), file) for file in Path(papers).rglob("*.pdf")]
    for entry in re.split(r"\n(?=@)", Path(bibliography).read_text()):
        title = _bib_field(entry, "title")
        if not title:
            continue
        author, year = (_bib_field(entry, "author") or "").split(",")[0].strip(), _bib_field(entry, "year")
        line = {"title": title, "author": author, "year": year}
        pmid = _bib_field(entry, "pmid")
        if not pmid:
            # The whole title first, then the part before a colon: PubMed does not match some long titles. The first
            # author and the year tell the paper from its errata and from comments on it.
            found = []
            # Last, its longer words one by one: a title with a slash, a bracket or a comma is not found as a phrase.
            by_word = " AND ".join(f"{word}[Title]" for word in re.findall(r"[A-Za-z][A-Za-z0-9]{4,}", title)[:7])
            for wording in dict.fromkeys((f"{title}[Title]", f"{title.split(':')[0]}[Title]", by_word)):
                query = f"{wording} AND {author}[Author] AND {year}[Date - Publication]"
                found = _politely(root, lambda: pubmed.search(query, 3))["pmids"]
                if len(found) == 1:
                    break
            if len(found) != 1:
                done.append({**line, "left": f"PubMed gives {len(found)} papers with this title, first author and year"})
                continue
            pmid = found[0]
        start = unicodedata.normalize("NFC", author)
        words = set(re.findall(r"[a-z]{5,}", title.lower()))
        files = sorted(file for name, file in on_disk if name.startswith(start) and f" {year} - " in name
                       and len(words & set(re.findall(r"[a-z]{5,}", name.lower()))) >= min(3, len(words)))
        if len(files) != 1:
            done.append({**line, "pmid": pmid, "left": f"{len(files)} PDFs match under {papers}"})
            continue
        try:
            kept = add_fulltext(root, pmid, files[0])
        except ValueError as problem:
            done.append({**line, "pmid": pmid, "left": str(problem)})
            continue
        done.append({**line, "pmid": pmid, "words": len(kept["text"].split()), "file": files[0].name if kept["added_from"] else None})
    return done


def _bib_field(entry: str, name: str) -> str | None:
    """The value of one field of a BibTeX entry, with its line breaks and quoting removed."""
    found = re.search(rf'^\s*{name}\s*=\s*(.*?),?\s*$(?=\n\s*\w+\s*=|\n\}})', entry, re.S | re.M | re.I)
    if not found:
        return None
    # Braces protect capitals in BibTeX ("{C}-reactive"); they are not part of the text.
    return " ".join(found.group(1).split()).strip('"').replace("{", "").replace("}", "").replace("\\%", "%").replace("\\&", "&")


def kept_fulltext(root, pmid: str) -> str | None:
    """A paper's full text if it is already kept, whether fetched or added from a file; nothing is fetched."""
    kept = _cache(root) / f"{str(pmid).removeprefix('PMID:')}.fulltext.json"
    return (json.loads(kept.read_text())["text"] or None) if kept.exists() else None


def add_fulltext(root, pmid: str, file: Path, sure: bool = False) -> dict:
    """Keep a paper's full text from a file someone obtained: a PDF or plain text.

    Most papers have no open full text, and a quote can then only be checked against the abstract. A file added here
    is read and cited exactly as an open full text is. A PDF is turned into text with ``pdftotext``. As a guard
    against a file kept under the wrong number, most of the words of the paper's title in PubMed must appear in the
    text; ``sure`` skips that, for a scan whose title page did not come through.
    """
    pmid, file = str(pmid).removeprefix("PMID:"), Path(file)
    kept = _cache(root) / f"{pmid}.fulltext.json"
    if kept.exists():
        have = json.loads(kept.read_text())
        if have.get("text") and have.get("pmcid"):
            # The open text is rendered from the publisher's own markup, with its tables whole. Text taken out of a
            # PDF is rougher, and quotes already checked against the open text would no longer be found in it.
            return {**have, "added_from": None}
    title = _title(root, pmid)
    if file.suffix.lower() == ".pdf":
        if shutil.which("pdftotext") is None:
            raise RuntimeError("reading a PDF needs pdftotext (poppler); it is not installed")
        text = subprocess.run(["pdftotext", str(file), "-"], check=True, capture_output=True, text=True).stdout
        # Read as running text, a table comes out one cell to a line, a column at a time, and which number belongs
        # to which row is lost. The same file set out as on the page keeps each row on one line; it is kept beside
        # the text, for tables only (see tables): its lines run across the columns of a page, so it is not prose.
        layout = subprocess.run(["pdftotext", "-layout", str(file), "-"], check=True, capture_output=True, text=True).stdout
        layout = "\n".join(line.rstrip() for line in layout.replace("\x0c", "\n").split("\n"))
    else:
        text, layout = file.read_text(), None
    text = "\n".join(line.rstrip() for line in text.replace("\x0c", "\n").split("\n"))
    if len(text.split()) < 300:
        raise ValueError(f"{file.name} gives only {len(text.split())} words of text; a scanned PDF needs text recognition first")
    words = [word for word in re.findall(r"[a-z]{4,}", title.lower())]
    squashed = re.sub(r"[^a-z]", "", text.lower())
    found = [word for word in words if word in squashed]
    if not sure and words and len(found) < 0.6 * len(words):
        raise ValueError(f"{file.name} does not look like PMID:{pmid} ({title!r}): only {len(found)} of {len(words)} title "
                         "words are in it")
    return _store(root, pmid, "fulltext", {"title": title, "text": text, "pmcid": None, "added_from": file.name,
                                           **({"layout": layout} if layout else {})})


def matching_lines(text: str, pattern: str, around: int = 0) -> list[str]:
    """Lines of a full text that match a regular expression, case ignored, with ``around`` lines either side."""
    lines = text.split("\n")
    hits = [index for index, line in enumerate(lines) if re.search(pattern, line, re.IGNORECASE)]
    wanted = sorted({near for index in hits for near in range(max(0, index - around), min(len(lines), index + around + 1))})
    return [lines[index] for index in wanted]


# --- tables --------------------------------------------------------------------

# A row of a table in an open full text, as pubmed.render_table wrote it: ``Table 1 (caption) :: row :: column = value; ...``.
_ROW = re.compile(r"^(?P<label>\S+(?: \S+){0,3}) \((?P<caption>.*?)\) :: (?P<row>.*?) :: (?P<values>.*)$")
# Where a table starts in a page set out as printed: "Table 3." or "TABLE IV" at the start of a line or of a column.
_CAPTION = re.compile(r"(?:^|\s{3,})(?P<label>(?:Table|TABLE)\s+(?:\d+|[IVX]+))\b[.:]?\s*(?P<caption>.*)$")
TABLE_LINES = 45  # of a page set out as printed, how many lines after a caption are shown at most


def tables(root, pmid: str, lines: int = TABLE_LINES, read=paper) -> dict:
    """A paper's tables, from its kept full text: ``{"title", "from", "tables"}``.

    What can be had depends on what was kept, and nothing is fetched beyond what reading the full text fetches.

    - An open full text was rendered from the publisher's markup with one line to a table row. Its tables are put
      back together from those lines: ``{"label", "caption", "columns", "rows"}``, a row being ``{"name", "cells",
      "aligned", "quote"}`` with one cell to a column. The rendering left out empty cells and named a column by the
      last line of its heading, so where column names repeat (Mean, SD, Mean, SD) and a row has fewer cells than
      there are columns, which cells are missing cannot be told: the row is given as it stands with ``aligned``
      false, and is never guessed into columns.
    - A paper added from a PDF has its pages kept set out as printed. Each table is the lines that follow its
      caption, as they are: ``{"label", "caption", "lines", "at"}``. Columns are those of the page, and text of a
      neighbouring column of the page may run through them.

    Raises ``LookupError`` if there are no tables to be found, or the paper was added before layouts were kept.
    """
    pmid = str(pmid).removeprefix("PMID:")
    source = read(root, pmid, "fulltext")
    if source.get("pmcid"):
        found = _rendered_tables(source["text"])
        origin = f"open full text, PMC{str(source['pmcid']).removeprefix('PMC')}"
    elif source.get("layout"):
        found = _layout_tables(source["layout"], lines)
        origin = f"pages of {source['added_from']} set out as printed"
    else:
        raise LookupError(f"PMID:{pmid} was added from {source.get('added_from') or 'a file'} as running text only, which does not keep "
                          "the rows of a table. Add its PDF again: mech lit add <pmid> --file <pdf>")
    if not found:
        raise LookupError(f"no tables found in the {origin.split(',')[0]} of PMID:{pmid}")
    return {"pmid": pmid, "title": source["title"], "from": origin, "tables": found}


def _rendered_tables(text: str) -> list[dict]:
    found: dict[tuple, dict] = {}
    for line in text.split("\n"):
        match = _ROW.match(line)
        if not match:
            continue
        table = found.setdefault((match["label"], match["caption"]), {"label": match["label"], "caption": match["caption"], "rows": []})
        cells = []
        for piece in match["values"].split("; "):
            name, equals, value = piece.partition(" = ")
            if equals:
                cells.append([name, value])
            elif cells:  # a value with a semicolon in it
                cells[-1][1] += "; " + piece
            else:
                cells.append(["", piece])
        table["rows"].append({"name": match["row"], "given": cells, "quote": line})
    for table in found.values():
        fullest = max(table["rows"], key=lambda row: len(row["given"]))
        names = [name for name, _ in fullest["given"]]
        repeated = len(set(names)) < len(names)
        table["columns"] = names
        for row in table["rows"]:
            given = row.pop("given")
            own = [name for name, _ in given]
            if own == names:
                row["cells"], row["aligned"] = [value for _, value in given], True
            elif not repeated and len(set(own)) == len(own) and set(own) <= set(names):
                by_name = dict(given)
                row["cells"], row["aligned"] = [by_name.get(name, "") for name in names], True
            else:
                # Its columns cannot be told from its names. Keep what it says, name by name.
                row["cells"], row["aligned"] = [f"{name} = {value}" for name, value in given], False
    return list(found.values())


def _layout_tables(layout: str, lines: int) -> list[dict]:
    page = layout.split("\n")
    starts = [(index, match) for index, line in enumerate(page) if (match := _CAPTION.search(line))]
    found = []
    for position, (index, match) in enumerate(starts):
        end = min(index + lines + 1, starts[position + 1][0] if position + 1 < len(starts) else len(page))
        block, filled = [], 0
        for offset, line in enumerate(page[index:end]):
            # Two empty lines running, once there is something of a table, are taken as its end.
            if filled >= 3 and not line.strip() and offset + 1 < end - index and not page[index + offset + 1].strip():
                break
            block.append(line)
            filled += bool(line.strip())
        while block and not block[-1].strip():
            block.pop()
        found.append({"label": " ".join(match["label"].split()), "caption": match["caption"].strip(), "lines": block, "at": index + 1})
    return found


def render_tables(found: dict, only: str | None = None, quotes: bool = False) -> list[str]:
    """The tables of ``tables`` as lines to print: rows and columns under each caption.

    ``only`` keeps the tables with that label ("Table 2"). With ``quotes``, each row is followed by the text to give
    as the ``quote`` of a citation that rests on it.
    """
    wanted = [table for table in found["tables"] if only is None or table["label"].lower() == " ".join(only.split()).lower()]
    if not wanted:
        raise LookupError(f"PMID:{found['pmid']} has no {only!r}; it has {sorted({table['label'] for table in found['tables']})}")
    out = [found["title"], f"PMID:{found['pmid']}, {found['from']}", ""]
    for table in wanted:
        out.append(f"{table['label']}. {table['caption']}".rstrip(". ") if table["caption"] else table["label"])
        if "lines" in table:
            out.append(f"  (line {table['at']} on; columns as on the page, and text of a neighbouring column may run through them."
                       + (" A quote may run over lines that follow one another.)" if quotes else ")"))
            for line in table["lines"][1:]:
                out.append(line)
                if quotes and len(passages.squash(line)) >= MIN_QUOTE:
                    out.append(f"    quote: {passages.squash(line)}")
        else:
            grid = [["", *table["columns"]], *[[row["name"], *row["cells"]] for row in table["rows"] if row["aligned"]]]
            widths = [max(len(line[column]) for line in grid if column < len(line)) for column in range(len(grid[0]))]
            out.append(" | ".join(cell.ljust(width) for cell, width in zip(grid[0], widths)).rstrip())
            for row in table["rows"]:
                if row["aligned"]:
                    out.append(" | ".join(cell.ljust(width) for cell, width in zip([row["name"], *row["cells"]], widths)).rstrip())
                else:
                    out.append(f"{row['name']} | NOT IN COLUMNS (cells are missing and column names repeat): " + "; ".join(row["cells"]))
                if quotes:
                    out.append(f"    quote: {row['quote']}")
        out.append("")
    return out[:-1]


MIN_QUOTE = 20  # characters; anything shorter is too little to stand as evidence


def in_paper(source: dict, quote: str) -> str | None:
    """Where a quote is found in a paper as read: ``"text"``, ``"table"``, or None if it is not there word for word.

    A quote is looked for in the paper's text with spacing squashed. In an open full text a table row is a line of
    that text, so a cell is quoted as its row's line from the start through the cell wanted, and is found like any
    other quote. In a paper added from a PDF the text has a table's cells one to a line, a column at a time, so a
    row is quoted instead from the page set out as printed, spacing squashed: its line, or lines of one table that
    follow one another, as a group heading and the row under it. Only within a table as ``tables`` finds it: lines
    of the page elsewhere run across columns of prose, and joining them could make a sentence nobody wrote.
    """
    if quote in passages.squash(source["text"]):
        return "table" if quote.startswith("Table") else "text"
    if source.get("layout") and any(quote in passages.squash("\n".join(table["lines"])) for table in _layout_tables(source["layout"], TABLE_LINES)):
        return "table"
    return None


# --- what a citation is about -------------------------------------------------

def target_text(target: dict) -> str:
    """A target as one string: ``components/copper-brain-copper#parameter:k_in``."""
    return f"{target['kind']}/{target['id']}" + (f"#{target['part']}" if target.get("part") else "")


def check_target(root, target: dict, pending=frozenset()) -> dict:
    """The target, normalized. Raises if it names nothing in the library.

    ``pending`` holds the ``(kind, id)`` of records about to be written with the citation: a whole record among them
    is a target although it is not in the library yet.
    """
    if set(target) - {"kind", "id", "part"} or target.get("kind") not in TARGET_KINDS:
        raise ValueError(f"a target is {{kind, id, part}} with kind one of {TARGET_KINDS}, got {target}")
    if target.get("part") is None and (target["kind"], target.get("id")) in pending:
        return {"kind": target["kind"], "id": target["id"]}
    record = records.read(root, target["kind"], target["id"])
    part = target.get("part")
    if part is None:
        return {"kind": target["kind"], "id": target["id"]}
    sort, _, name = part.partition(":")
    if target["kind"] != "components" or sort not in PARTS or not name:
        raise ValueError(f"a part is one of {PARTS} of a component, as 'parameter:k_bile', got {part!r} on {target['kind']}")
    ids = model_ids(str(composite.model_path(root, record)))
    have = {"parameter": {p["name"] for p in record["parameters"]}, "pool": {*ids["species"], *_summed_pools(root, record, ids["species"])},
            "flux": set(_reactions(root, record)), "input": {p["name"] for p in record["inputs"]},
            "output": {p["name"] for p in record["outputs"]}}[sort]
    if name not in have:
        raise ValueError(f"{records.ref(record)} has no {sort} {name!r}; it has {sorted(have)}")
    return {"kind": "components", "id": target["id"], "part": part}


def _summed_pools(root, component: dict, species) -> set[str]:
    """Quantities the model text defines as a plain sum of pools, such as all liver copper or the two forms of plasma copper
    outside ceruloplasmin. A sum of pools is a pool: a citation about it stays valid when one pool is split in two."""
    found = set()
    for name, terms in re.findall(r"^\s*(\w+)\s*:=\s*(\w+(?:\s*\+\s*\w+)+)\s*;", composite.model_text(root, component), re.M):
        if all(term.strip() in species for term in terms.split("+")):
            found.add(name)
    return found


def _reactions(root, component: dict) -> list[str]:
    from mech_vivarium import definitions
    return list(definitions.reactions(composite.model_text(root, component))) if component["model"]["format"] == "antimony" else []


def citation_id(target: dict, passage_id: str) -> str:
    return "citation-" + hashlib.sha1(f"{target_text(target)}|{passage_id}".encode()).hexdigest()[:10]


def _today() -> str:
    return datetime.date.today().isoformat()


# --- writing citations and differences ----------------------------------------

def checked(root, finding: dict, read=paper, pending=frozenset()) -> tuple[dict, str, dict, str]:
    """Check one citation without writing it: its fields, its target, and its quote against the paper.

    Returns the normalized target, the PMID, the paper as read, and the quote with its spacing squashed.
    ``pending`` is as for ``check_target``.
    """
    allowed = {"key", "target", "pmid", "where", "quote", "says", "relation", "source_value", "model_value",
               "comparable", "evidence_source", "organism", "note", "passage", "runs", "readings", "templates"}
    if "passage" in finding:  # a passage the library already holds: an observation computed from a dataset, or an earlier quote
        if finding.keys() & {"pmid", "where", "quote"}:
            raise ValueError("a citation names a stored passage, or a pmid, where and quote, not both")
        missing = {"target", "says", "relation", "evidence_source"} - finding.keys()
        if missing or finding.keys() - allowed or finding["relation"] not in RELATIONS or finding["evidence_source"] not in SOURCES:
            raise ValueError(f"a citation of a stored passage is missing {sorted(missing)}, has unknown {sorted(finding.keys() - allowed)}, or a bad relation or evidence_source")
        stored = records.read(root, "passages", finding["passage"])
        return check_target(root, finding["target"], pending), stored["source"]["reference"], {"stored": stored}, stored["text"]
    missing = {"target", "pmid", "where", "quote", "says", "relation", "evidence_source"} - finding.keys()
    if missing or finding.keys() - allowed:
        raise ValueError(f"a citation is missing {sorted(missing)} or has unknown {sorted(finding.keys() - allowed)}")
    if finding["relation"] not in RELATIONS or finding["evidence_source"] not in SOURCES:
        raise ValueError(f"relation must be one of {RELATIONS} and evidence_source one of {SOURCES}: {finding['relation']!r}, {finding['evidence_source']!r}")
    target = check_target(root, finding["target"], pending)
    pmid = str(finding["pmid"]).removeprefix("PMID:")
    source = read(root, pmid, finding["where"])
    quote = passages.squash(finding["quote"])
    if len(quote) < MIN_QUOTE:
        raise ValueError(f"a quote of {len(quote)} characters is too short to stand as evidence: {quote!r}")
    if in_paper(source, quote) is None:
        raise ValueError(f"not word for word in the {finding['where']} of PMID:{pmid}: {quote!r}")
    return target, pmid, source, quote


def check(root, findings: dict, read=paper) -> list[dict]:
    """What would be turned away if a findings file were recorded, without writing anything."""
    problems, relations = [], {}
    for index, finding in enumerate(findings.get("citations") or []):
        try:
            target, _, _, _ = checked(root, finding, read)
            relations[finding.get("key")] = (finding["relation"], target["kind"], target["id"])
        except (ValueError, LookupError, KeyError) as problem:
            problems.append({"citation": finding.get("key") or index, "pmid": finding.get("pmid"), "why": str(problem)})
    claimed = set()
    for difference in findings.get("differences") or []:
        try:
            target = check_target(root, difference["target"])
            cites = difference["cites"]
            bad = [key for key in cites if relations.get(key) != ("differs", target["kind"], target["id"])]
            if bad or not cites or difference.get("kind") not in DIFFERENCE_KINDS or not difference.get("model") or not difference.get("literature") or not difference.get("id"):
                raise ValueError(f"needs id, kind in {DIFFERENCE_KINDS}, model, literature, and cites naming checked 'differs' citations of the same record; bad cites {bad}")
            claimed.update(cites)
        except (ValueError, KeyError) as problem:
            problems.append({"difference": difference.get("id"), "why": str(problem)})
    for key, (relation, _, _) in relations.items():
        if relation == "differs" and key not in claimed:
            problems.append({"citation": key, "why": "reports a difference and belongs to no difference in the file"})
    return problems


def cite(root, finding: dict, model: str | None, author: str, read=paper) -> tuple[dict, list[dict]]:
    """Record one citation: check the target and the quote, store the passage, write the record.

    Returns the citation and the actions taken. Raises ``ValueError`` if the target does not
    exist, a field is not allowed, or the quote is not word for word in the paper; raises
    ``LookupError`` if the paper has no such text to check against.
    """
    target, pmid, source, quote = checked(root, finding, read)
    actions = []
    passage, status = (source["stored"], "unchanged") if "stored" in source else passages.add_passage(
        root, quote, {"reference": f"PMID:{pmid}", "title": source["title"]},
        {"resource": WHERE[finding["where"]], "cited_for": target_text(target), "relation": finding["relation"],
         "evidence_source": finding["evidence_source"], "organism": finding.get("organism") or "not stated",
         **({"pmcid": f"PMC{source['pmcid']}", "where": in_paper(source, quote)}
            if finding["where"] == "fulltext" else {}),
         "explanation": f"Found by a literature search made to source the model, and quoted from the paper's "
                        f"{'open-access full text' if finding['where'] == 'fulltext' else 'abstract; the paper itself was not read'}."},
        {"species": HUMAN if finding["evidence_source"] == "HUMAN_CLINICAL" else None, **({"model": model} if model else {})}, [])
    if status != "unchanged":
        actions.append({"wrote": "passage", "ref": records.ref(passage), "status": status})
    identifier = citation_id(target, passage["id"])
    body = {"id": identifier, "target": target, "passage": f"{passage['id']}@v{passage['version'] if 'stored' in source else 1}", "says": finding["says"].strip(),
            "relation": finding["relation"], "evidence_source": finding["evidence_source"],
            **{key: str(finding[key]).strip() for key in ("source_value", "model_value", "comparable", "organism", "note") if finding.get(key)},
            **_read(root, finding, model), "written_by": author}
    if records.versions(root, "citations", identifier):
        existing = records.read(root, "citations", identifier)
        if {key: existing.get(key) for key in body} == body and existing.keys() - {"version", "created"} == body.keys():
            return existing, actions
    written = records.append(root, "citations", {**body, "created": _today()})
    actions.append({"wrote": "citation", "ref": records.ref(written), "relation": written["relation"], "target": target_text(target)})
    return written, actions


def _read(root, given: dict, model: str | None) -> dict:
    """The readings a citation or difference carries, each with the value the model gives now.

    A record may say what the model has in words (``model_value``, ``model``). Where that is a number the model
    produces, it should also carry readings: how the number is got. Then a later change to the model that moves it
    is found by working the readings out again (``readings.stale``), and not by someone rereading the sentence.
    """
    if not given.get("readings"):
        if given.get("runs") or given.get("templates"):
            raise ValueError("runs or templates are given and nothing is read")
        return {}
    if not model:
        raise ValueError("readings need the model they are read from: give the file's model")
    # Named read_from and not model: a difference already uses "model" for what the model has, in words.
    read = readings.with_values(root, model, given.get("runs") or [], given["readings"])
    templates = dict(given.get("templates") or {})
    kind = "differences" if "cites" in given or "literature" in given else "citations"
    unknown = sorted(set(templates) - set(readings.TEMPLATED[kind]))
    if unknown:
        raise ValueError(f"templates may be given for {readings.TEMPLATED[kind]}, not {unknown}")
    # The templated sentences are worked out here and stored as the fields themselves, beside the templates.
    return {"read_from": model, "runs": list(given.get("runs") or []), "readings": read,
            **({"templates": templates, **readings.render(templates, read)} if templates else {})}


def differ(root, difference: dict, citations: dict, author: str) -> tuple[dict, list[dict]]:
    """Record one difference between the model and what is published.

    ``citations`` maps the keys used in the findings file to citation records. A difference names
    the citations it rests on by key; each must be about the same record and report ``differs``.
    """
    allowed = {"id", "target", "kind", "model", "literature", "cites", "size", "reconcile", "standing", "explanation", "tests", "runs", "readings", "templates", "of_model"}
    missing = {"id", "target", "kind", "model", "literature", "cites"} - difference.keys()
    if missing or difference.keys() - allowed:
        raise ValueError(f"a difference is missing {sorted(missing)} or has unknown {sorted(difference.keys() - allowed)}")
    standing = difference.get("standing", "open")
    if difference["kind"] not in DIFFERENCE_KINDS or standing not in STANDINGS:
        raise ValueError(f"kind must be one of {DIFFERENCE_KINDS} and standing one of {STANDINGS}: {difference['kind']!r}, {standing!r}")
    if standing != "open" and not difference.get("explanation"):
        raise ValueError(f"a difference that is {standing} needs an explanation")
    target = check_target(root, difference["target"])
    unknown = [key for key in difference["cites"] if key not in citations]
    if unknown or not difference["cites"]:
        raise ValueError(f"difference {difference['id']} cites {unknown or 'nothing'}; a difference rests on citations in the same file")
    cited = [citations[key] for key in difference["cites"]]
    wrong = [records.ref(c) for c in cited if c["relation"] != "differs" or (c["target"]["kind"], c["target"]["id"]) != (target["kind"], target["id"])]
    if wrong:
        raise ValueError(f"difference {difference['id']} rests on citations that do not report a difference in {target['id']}: {wrong}")
    for reference in difference.get("tests") or []:
        records.read_ref(root, "tests", reference)
    identifier = "difference-" + re.sub(r"[^a-z0-9]+", "-", difference["id"].lower()).strip("-")
    body = {"id": identifier, "target": target, "kind": difference["kind"], "model": difference["model"].strip(),
            "literature": difference["literature"].strip(), "citations": sorted(records.ref(c) for c in cited),
            "standing": standing,
            **{key: difference[key].strip() for key in ("size", "reconcile", "explanation") if difference.get(key)},
            **({"tests": list(difference["tests"])} if difference.get("tests") else {}),
            **_read(root, difference, difference.get("of_model")), "written_by": author}
    if records.versions(root, "differences", identifier):
        existing = records.read(root, "differences", identifier)
        if {key: existing.get(key) for key in body} == body and existing.keys() - {"version", "created"} == body.keys():
            return existing, []
    written = records.append(root, "differences", {**body, "created": _today()})
    return written, [{"wrote": "difference", "ref": records.ref(written), "target": target_text(target)}]


def difference_faults(root) -> list[dict]:
    """Differences that cite a citation's old version, or rest on citations that no longer report a difference.

    A difference rests on ``differs`` citations. When a citation is restated the difference still names the version
    it was written against, and when a restated citation comes to support the model the difference has lost that leg.
    Only open differences are held to this: one that was changed or explained is history.
    """
    faults = []
    for difference in records.latest(root, "differences"):
        if difference["standing"] != "open":
            continue  # a difference that was changed or explained is kept as it was written, with what it then cited
        latest = [records.read(root, "citations", reference.rpartition("@v")[0]) for reference in difference["citations"]]
        old = [reference for reference, citation in zip(difference["citations"], latest) if records.ref(citation) != reference]
        lost = [records.ref(citation) for citation in latest if citation["relation"] != "differs"]
        if old or lost:
            faults.append({"difference": records.ref(difference), "standing": difference["standing"], "old_versions": old, "no_longer_differs": lost,
                           "left": [records.ref(citation) for citation in latest if citation["relation"] == "differs"]})
    return faults


def refresh_differences(root) -> dict:
    """Point every difference at the latest version of its citations and drop those that no longer report a difference.

    A difference left with no such citation is not rewritten: whether it still stands is for a person to say. It is
    returned under ``emptied``.
    """
    refreshed, emptied = [], []
    for fault in difference_faults(root):
        if not fault["left"]:
            emptied.append(fault["difference"])
            continue
        difference = records.read_ref(root, "differences", fault["difference"])
        new = records.append(root, "differences", {**{k: v for k, v in difference.items() if k != "version"}, "citations": sorted(fault["left"]), "created": _today()})
        refreshed.append(records.ref(new))
    return {"refreshed": refreshed, "emptied": emptied}


def ingest(root, findings: dict, author: str = "hand", read=paper) -> tuple[list[dict], list[dict]]:
    """Record a file of findings. Returns the actions taken and what was turned away, each with its reason.

    ``findings`` has ``model`` (the models record the passages are gathered for), ``citations`` and
    ``differences``. A citation that fails its checks is turned away and the rest go in; a
    difference that rests on one that was turned away is turned away with it. Running the same
    file again writes nothing new, so a file can be corrected and run again.
    """
    unknown = findings.keys() - {"model", "citations", "differences"}
    if unknown:
        raise ValueError(f"unknown top-level keys {sorted(unknown)}")
    model = findings.get("model")
    if model:
        records.read(root, "models", model)
    actions, rejected, by_key = [], [], {}
    for index, finding in enumerate(findings.get("citations") or []):
        try:
            citation, done = cite(root, finding, model, author, read)
        except (ValueError, LookupError, KeyError) as problem:
            rejected.append({"citation": finding.get("key") or index, "pmid": finding.get("pmid"), "why": str(problem)})
            continue
        actions.extend(done)
        if finding.get("key"):
            by_key[finding["key"]] = citation
    for difference in findings.get("differences") or []:
        try:
            _, done = differ(root, {**difference, **({"of_model": model} if difference.get("readings") else {})}, by_key, author)
        except (ValueError, KeyError) as problem:
            rejected.append({"difference": difference.get("id"), "why": str(problem)})
            continue
        actions.extend(done)
    unclaimed = [records.ref(c) for c in by_key.values() if c["relation"] == "differs"
                 and not any(records.ref(c) in d["citations"] for d in records.latest(root, "differences"))]
    for reference in unclaimed:
        rejected.append({"citation": reference, "why": "reports a difference and belongs to no difference record; it was written, add the difference"})
    return actions, rejected


# --- reading them back --------------------------------------------------------

def citations_of(root, kind: str, record_id: str) -> list[dict]:
    return [c for c in records.latest(root, "citations") if (c["target"]["kind"], c["target"]["id"]) == (kind, record_id)]


def coverage(root, component_ids: list[str]) -> dict:
    """For each component, which parameters have a citation of each relation and which have none."""
    out = {}
    for component_id in component_ids:
        component = records.read(root, "components", component_id)
        by_part = {}
        for citation in citations_of(root, "components", component_id):
            by_part.setdefault(citation["target"].get("part"), set()).add(citation["relation"])
        names = [p["name"] for p in component["parameters"]]
        out[component_id] = {"parameters": len(names), "cited": sorted(n for n in names if f"parameter:{n}" in by_part),
                             "uncited": sorted(n for n in names if f"parameter:{n}" not in by_part),
                             "differs": sorted(part for part, relations in by_part.items() if "differs" in relations and part),
                             "structure": sorted(by_part.get(None, ()))}
    return out
