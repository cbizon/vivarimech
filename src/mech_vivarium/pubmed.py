"""PubMed search and abstracts, and open-access full text from PubMed Central, through NCBI
E-utilities.

Full text is rendered as plain lines the worker can quote exactly. A table becomes one
self-contained line per data row, naming the table, the row and each column, because a bare
row of numbers means nothing once it is lifted out of its table.
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


# NCBI asks for no more than three requests a second without a key. Stay well under it, and wait
# and try again when told to slow down.
MIN_INTERVAL_SECONDS = 0.5
RETRIES = 5
_last_request = [0.0]


def _fetch(url: str) -> bytes:
    for attempt in range(RETRIES):
        wait = MIN_INTERVAL_SECONDS - (time.monotonic() - _last_request[0])
        if wait > 0:
            time.sleep(wait)
        _last_request[0] = time.monotonic()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mech-prototype"}), timeout=90) as response:
                return response.read()
        except urllib.error.HTTPError as problem:
            if problem.code != 429 or attempt == RETRIES - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("unreachable")


def _get(endpoint: str, **params) -> bytes:
    return _fetch(f"{EUTILS}/{endpoint}?{urllib.parse.urlencode({'db': 'pubmed', 'tool': 'mech-prototype', **params})}")


def search(query: str, limit: int = 5) -> dict:
    """``{"count": total matches, "pmids": [first ``limit`` ids, most relevant first]}``."""
    found = json.loads(_get("esearch.fcgi", term=query, retmax=limit, retmode="json", sort="relevance"))["esearchresult"]
    return {"count": int(found["count"]), "pmids": found["idlist"]}


def parse_articles(xml: bytes) -> list[dict]:
    articles = []
    for article in ET.fromstring(xml).iter("PubmedArticle"):
        abstract = " ".join("".join(part.itertext()).strip() for part in article.iter("AbstractText"))
        articles.append({
            "pmid": article.findtext(".//PMID"),
            "title": "".join(article.find(".//ArticleTitle").itertext()).strip(),
            "abstract": " ".join(abstract.split()),
        })
    return articles


def fetch(pmids: list[str]) -> list[dict]:
    """Title and abstract for each id. Articles without an abstract come back with an empty one."""
    if not pmids:
        return []
    return parse_articles(_get("efetch.fcgi", id=",".join(pmids), retmode="xml"))


def _get_from(db: str, endpoint: str, **params) -> bytes:
    return _fetch(f"{EUTILS}/{endpoint}?{urllib.parse.urlencode({'db': db, 'tool': 'mech-prototype', **params})}")


def pmc_id(pmid: str) -> str | None:
    """The PubMed Central id of an article, if it has full text there."""
    found = json.loads(_get_from("pmc", "elink.fcgi", dbfrom="pubmed", id=pmid, retmode="json"))
    for linkset in found.get("linksets", []):
        for link in linkset.get("linksetdbs", []):
            if link["linkname"] == "pubmed_pmc" and link["links"]:
                return str(link["links"][0])
    return None


def _text(element) -> str:
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def render_table(table) -> list[str]:
    """One line per data row of a JATS table: ``Table 1 (caption) :: row :: column = value; ...``."""
    label, caption = _text(table.find("label")) or "Table", _text(table.find("caption"))
    heads = [[_text(cell) for cell in row] for row in table.findall(".//thead/tr")]
    columns = heads[-1] if heads else []
    lines = []
    for row in table.findall(".//tbody/tr"):
        cells = [_text(cell) for cell in row]
        if len(cells) < 2 or not any(cells[1:]):
            continue
        values = "; ".join(f"{columns[i] if i < len(columns) and columns[i] else f'column {i}'} = {value}"
                           for i, value in enumerate(cells[1:], start=1) if value)
        lines.append(f"{label} ({caption}) :: {cells[0]} :: {values}")
    return lines


def render_fulltext(xml: bytes, limit: int = 45000) -> str | None:
    """An article's tables and body paragraphs as plain lines, tables first. None if there is no body."""
    article = ET.fromstring(xml).find(".//article")
    body = article.find("body") if article is not None else None
    if body is None:
        return None
    lines = [line for table in article.iter("table-wrap") for line in render_table(table)]
    for section in body.iter("sec"):
        title = _text(section.find("title"))
        for paragraph in section.findall("p"):
            text = _text(paragraph)
            if text:
                lines.append(f"[{title}] {text}" if title else text)
    out, size = [], 0
    for line in lines:
        if size + len(line) > limit:
            break
        out.append(line)
        size += len(line) + 1
    return "\n".join(out) or None


def fulltext(pmcid: str) -> str | None:
    """The open-access full text of a PubMed Central article, rendered; None if it is not served."""
    return render_fulltext(_get_from("pmc", "efetch.fcgi", id=pmcid, retmode="xml"))


# --- what is behind a paper's numbers ----------------------------------------

# Identifiers of deposited data, by repository. Each pattern is specific enough not to fire on
# ordinary prose; plain numbers are never read as accessions.
ACCESSIONS = {
    "GEO": r"\bGSE\d{3,}\b", "SRA/BioProject": r"\b(?:PRJ[END][A-Z]\d+|SR[PX]\d{5,})\b", "ArrayExpress": r"\bE-[A-Z]{4}-\d+\b",
    "PRIDE/ProteomeXchange": r"\bPXD\d{6}\b", "MetaboLights": r"\bMTBLS\d+\b", "Metabolomics Workbench": r"\bST\d{6}\b",
    "dbGaP": r"\bphs\d{6}\b", "EGA": r"\bEGA[SD]\d{11}\b", "ClinicalTrials.gov": r"\bNCT\d{8}\b",
    "BioModels": r"\b(?:BIOMD|MODEL)\d{10}\b", "PDB": r"\bPDB(?: ID)?:? ?[1-9][A-Za-z0-9]{3}\b",
}
REPOSITORIES = ("zenodo.org", "figshare.com", "datadryad.org", "osf.io", "github.com", "gitlab.com", "synapse.org",
                "mendeley.com/datasets", "dataverse", "physionet.org", "ebi.ac.uk/biostudies", "doi.org/10.5061",
                "doi.org/10.5281", "doi.org/10.6084", "doi.org/10.17632", "data.4tu.nl", "doi.org/10.4121")
XLINK = "{http://www.w3.org/1999/xlink}href"


def data_trail(xml: bytes) -> dict | None:
    """What a PubMed Central article says is behind its numbers. None if there is no body.

    ``statements``: its data-availability text. ``supplementary``: its supplementary files, with
    label, caption and file name. ``accessions``: ``{"repository", "id"}`` for identifiers of
    deposited data found anywhere in the article. ``links``: links to data or code repositories.
    ``tables`` and ``figures`` count what is in the article itself.
    """
    article = ET.fromstring(xml).find(".//article")
    if article is None or article.find("body") is None:
        return None
    statements = [_text(found) for found in article.iter("sec") if found.get("sec-type") in ("data-availability", "supplementary-material")
                  and "data" in _text(found.find("title")).lower()]
    statements += [_text(found) for found in article.iter("notes") if found.get("notes-type") == "data-availability"]
    statements += [_text(section) for section in article.iter("sec")
                   if re.search(r"data (and \w+ )?(availability|sharing|access)|availability of data", _text(section.find("title")), re.I)]
    supplementary = [{"label": _text(item.find("label")), "caption": _text(item.find("caption"))[:300],
                      "file": next((media.get(XLINK) for media in item.iter("media")), None)}
                     for item in article.iter("supplementary-material")]
    text = _text(article)
    accessions = sorted({(repository, match) for repository, pattern in ACCESSIONS.items() for match in re.findall(pattern, text)})
    links = sorted({link.get(XLINK) for link in [*article.iter("ext-link"), *article.iter("uri")]
                    if link.get(XLINK) and any(repository in link.get(XLINK) for repository in REPOSITORIES)})
    return {"statements": list(dict.fromkeys(statements)), "supplementary": supplementary,
            "accessions": [{"repository": repository, "id": found} for repository, found in accessions], "links": links,
            "tables": len(list(article.iter("table-wrap"))), "figures": len(list(article.iter("fig")))}
