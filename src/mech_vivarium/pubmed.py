"""PubMed search and abstracts through NCBI E-utilities."""

import json
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _get(endpoint: str, **params) -> bytes:
    url = f"{EUTILS}/{endpoint}?{urllib.parse.urlencode({'db': 'pubmed', 'tool': 'mech-prototype', **params})}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "mech-prototype"}), timeout=60) as response:
        return response.read()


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
