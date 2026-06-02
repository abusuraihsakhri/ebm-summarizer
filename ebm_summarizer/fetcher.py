"""
ebm_summarizer.fetcher
~~~~~~~~~~~~~~~~~~~~~~
Fetches article metadata and abstracts from PubMed using NCBI E-utilities.
No third-party dependencies — pure stdlib urllib.

API used: NCBI E-utilities (https://www.ncbi.nlm.nih.gov/books/NBK25499/)
Rate limit: 3 requests/sec without API key; 10/sec with NCBI_API_KEY env var.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import defusedxml.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

# ── Constants ────────────────────────────────────────────────────────────

ESEARCH_URL  = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL   = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
ELINK_URL    = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"

# Maximum abstract length we will pass downstream (characters)
MAX_ABSTRACT_CHARS = 8_000

# Request timeout (seconds)
REQUEST_TIMEOUT = 20

# PMID: 1-8 digits
_PMID_RE = re.compile(r"^\d{1,8}$")

# DOI: permissive but sane — must start with 10.
_DOI_RE  = re.compile(r"^10\.\d{4,}[\S]{1,200}$")


# ── Errors ───────────────────────────────────────────────────────────────

class FetchError(Exception):
    """Raised when a PubMed fetch fails."""
    pass


# ── Data model ───────────────────────────────────────────────────────────

@dataclass
class Article:
    """Metadata for a single PubMed article."""
    pmid: str
    title: str
    abstract: str
    authors: list[str]
    journal: str
    year: str
    doi: str = ""
    publication_types: list[str] = field(default_factory=list)
    mesh_terms: list[str] = field(default_factory=list)

    @property
    def citation(self) -> str:
        """Short citation string for display."""
        first_author = self.authors[0] if self.authors else "Unknown"
        et_al = " et al." if len(self.authors) > 1 else ""
        return f"{first_author}{et_al} {self.journal} {self.year}. PMID: {self.pmid}"

    @property
    def has_abstract(self) -> bool:
        return bool(self.abstract.strip())


# ── Input validation ─────────────────────────────────────────────────────

def validate_pmid(raw: str) -> str:
    """
    Validate and normalise a PMID string.
    Raises FetchError if the value is not a valid PMID.
    """
    pmid = raw.strip()
    if not _PMID_RE.match(pmid):
        raise FetchError(
            f"Invalid PMID: {pmid!r}. "
            "PMIDs are 1–8 digit numbers (e.g. 33979150)."
        )
    return pmid


def validate_doi(raw: str) -> str:
    """
    Validate and normalise a DOI string.
    Raises FetchError if the value does not look like a DOI.
    """
    doi = raw.strip()
    # Strip common URL prefixes
    for prefix in ("https://doi.org/", "http://doi.org/", "doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix):]
    if not _DOI_RE.match(doi):
        raise FetchError(
            f"Invalid DOI: {raw!r}. "
            "DOIs must start with '10.' (e.g. 10.1056/NEJMoa2001017)."
        )
    return doi


def classify_input(raw: str) -> tuple[str, str]:
    """
    Classify user input as 'pmid' or 'doi'.
    Returns (kind, normalised_value).
    Raises FetchError if neither.
    """
    stripped = raw.strip()
    # Try PMID first (pure digits)
    if re.match(r"^\d+$", stripped):
        return "pmid", validate_pmid(stripped)
    # Otherwise try DOI
    return "doi", validate_doi(stripped)


# ── HTTP helpers ─────────────────────────────────────────────────────────

def _get_ncbi_key() -> Optional[str]:
    """Return NCBI API key from environment if set (optional)."""
    return os.environ.get("NCBI_API_KEY") or None


def _fetch_url(url: str, params: dict) -> str:
    """
    GET a URL with query params. Returns response body as str.
    Raises FetchError on network or HTTP errors.
    """
    ncbi_key = _get_ncbi_key()
    if ncbi_key:
        params["api_key"] = ncbi_key

    full_url = url + "?" + urllib.parse.urlencode(params)

    try:
        with urllib.request.urlopen(full_url, timeout=REQUEST_TIMEOUT) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise FetchError(
            f"PubMed returned HTTP {exc.code} for URL: {url}"
        ) from None
    except urllib.error.URLError as exc:
        raise FetchError(
            f"Network error contacting PubMed: {exc.reason}"
        ) from None
    except TimeoutError:
        raise FetchError(
            f"PubMed request timed out after {REQUEST_TIMEOUT}s."
        ) from None


# ── DOI → PMID resolution ────────────────────────────────────────────────

def doi_to_pmid(doi: str) -> str:
    """
    Resolve a DOI to a PMID via PubMed esearch.
    Raises FetchError if not found or ambiguous.
    """
    params = {
        "db": "pubmed",
        "term": f"{doi}[DOI]",
        "retmode": "json",
        "retmax": "2",
    }
    raw = _fetch_url(ESEARCH_URL, params)

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise FetchError("PubMed esearch returned non-JSON response.") from None

    ids = data.get("esearchresult", {}).get("idlist", [])
    if not ids:
        raise FetchError(
            f"No PubMed record found for DOI: {doi}\n"
            "The article may not be indexed in PubMed, or the DOI may be incorrect."
        )
    if len(ids) > 1:
        raise FetchError(
            f"DOI {doi!r} matched multiple PubMed records: {ids}. "
            "Please use a PMID directly."
        )
    return ids[0]


# ── Main fetch function ───────────────────────────────────────────────────

def fetch_article(pmid: str) -> Article:
    """
    Fetch full article metadata and abstract from PubMed for a given PMID.
    Raises FetchError on any failure.
    """
    params = {
        "db": "pubmed",
        "id": pmid,
        "retmode": "xml",
        "rettype": "abstract",
    }
    raw = _fetch_url(EFETCH_URL, params)

    # Cap response size defensively
    if len(raw) > 500_000:
        raw = raw[:500_000]

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise FetchError(f"Could not parse PubMed XML response: {exc}") from None

    article_el = root.find(".//PubmedArticle")
    if article_el is None:
        raise FetchError(
            f"PMID {pmid} not found in PubMed, or the record has no article data."
        )

    # ── Title ─────────────────────────────────────────────────────────────
    title_el = article_el.find(".//ArticleTitle")
    title = "".join(title_el.itertext()).strip() if title_el is not None else "No title"

    # ── Abstract ──────────────────────────────────────────────────────────
    abstract_parts: list[str] = []
    for ab_el in article_el.findall(".//AbstractText"):
        label = ab_el.get("Label", "")
        text  = "".join(ab_el.itertext()).strip()
        if label:
            abstract_parts.append(f"{label}: {text}")
        else:
            abstract_parts.append(text)
    abstract = "\n".join(abstract_parts).strip()[:MAX_ABSTRACT_CHARS]

    # ── Authors ───────────────────────────────────────────────────────────
    authors: list[str] = []
    for auth_el in article_el.findall(".//Author"):
        last  = auth_el.findtext("LastName", "")
        initials = auth_el.findtext("Initials", "")
        if last:
            authors.append(f"{last} {initials}".strip())
        else:
            collective = auth_el.findtext("CollectiveName", "")
            if collective:
                authors.append(collective)

    # ── Journal + Year ────────────────────────────────────────────────────
    journal = article_el.findtext(".//Journal/Title", "") or \
              article_el.findtext(".//Journal/ISOAbbreviation", "Unknown Journal")

    year = (
        article_el.findtext(".//PubDate/Year") or
        article_el.findtext(".//PubDate/MedlineDate", "")[:4] or
        "Unknown"
    )

    # ── DOI ───────────────────────────────────────────────────────────────
    doi = ""
    for id_el in article_el.findall(".//ArticleId"):
        if id_el.get("IdType") == "doi":
            doi = id_el.text or ""
            break

    # ── Publication types ────────────────────────────────────────────────
    pub_types = [
        pt.text for pt in article_el.findall(".//PublicationType") if pt.text
    ]

    # ── MeSH terms ───────────────────────────────────────────────────────
    mesh_terms = [
        mh.findtext("DescriptorName", "")
        for mh in article_el.findall(".//MeshHeading")
    ]
    mesh_terms = [t for t in mesh_terms if t]

    return Article(
        pmid=pmid,
        title=title,
        abstract=abstract,
        authors=authors,
        journal=journal,
        year=year,
        doi=doi,
        publication_types=pub_types,
        mesh_terms=mesh_terms,
    )


def fetch_by_input(raw_input: str) -> Article:
    """
    Accept a PMID or DOI string, resolve to PMID, fetch and return Article.
    This is the single entry point for the CLI.
    """
    kind, value = classify_input(raw_input)
    if kind == "doi":
        pmid = doi_to_pmid(value)
    else:
        pmid = value
    # Respect NCBI rate limit
    time.sleep(0.35)
    return fetch_article(pmid)
