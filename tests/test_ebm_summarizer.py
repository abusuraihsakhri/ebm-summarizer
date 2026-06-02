"""
tests/test_ebm_summarizer.py
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Full test suite for ebm-summarizer.
All PubMed and API calls are mocked — no network traffic, no charges.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from ebm_summarizer.fetcher import (
    Article, FetchError,
    validate_pmid, validate_doi, classify_input,
    doi_to_pmid, fetch_article, fetch_by_input,
    _PMID_RE, _DOI_RE,
)
from ebm_summarizer.summarizer import (
    EBMSummary, RiskOfBiasFlag, SummarizerError,
    _get_api_key, _build_prompt, _parse_response, _redact, summarize,
)
from ebm_summarizer.display import render_markdown


# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture
def sample_article() -> Article:
    return Article(
        pmid="33979150",
        title="Dexamethasone in Hospitalized Patients with Covid-19",
        abstract=(
            "BACKGROUND: Coronavirus disease 2019 (Covid-19) is associated with diffuse lung "
            "damage. METHODS: In this controlled, open-label trial, we randomly assigned patients "
            "hospitalized with Covid-19 to receive dexamethasone 6mg once daily for up to 10 days "
            "or usual care. RESULTS: In the dexamethasone group, 28-day mortality was lower "
            "(22.9% vs. 25.7%; rate ratio 0.83; 95% CI 0.75-0.93; P<0.001). "
            "CONCLUSIONS: Dexamethasone reduced 28-day mortality in patients requiring "
            "respiratory support."
        ),
        authors=["Horby P", "Lim WS", "Emberson JR"],
        journal="N Engl J Med",
        year="2021",
        doi="10.1056/NEJMoa2021436",
        publication_types=["Randomized Controlled Trial", "Journal Article"],
        mesh_terms=["COVID-19", "Dexamethasone", "Mortality", "Respiration, Artificial"],
    )


def _make_api_json(overrides: dict | None = None) -> str:
    base = {
        "population": "Hospitalised adults with Covid-19.",
        "intervention": "Dexamethasone 6mg once daily for up to 10 days.",
        "comparator": "Usual care.",
        "outcome": "28-day all-cause mortality.",
        "study_design": "RCT",
        "sample_size": "6425 patients (2104 dexamethasone, 4321 usual care).",
        "follow_up": "28 days.",
        "main_result": "Dexamethasone reduced 28-day mortality in patients requiring respiratory support.",
        "effect_size": "Rate ratio 0.83, 95% CI 0.75–0.93, P<0.001.",
        "statistical_significance": "Significant",
        "risk_of_bias_flags": [
            {"domain": "Randomisation", "concern": "Low", "note": "Adequate randomisation."},
            {"domain": "Allocation concealment", "concern": "Low", "note": "Centralised."},
            {"domain": "Blinding", "concern": "High", "note": "Open-label trial."},
            {"domain": "Incomplete outcome data", "concern": "Low", "note": ""},
            {"domain": "Selective reporting", "concern": "Low", "note": ""},
            {"domain": "Conflicts of interest", "concern": "Low", "note": ""},
        ],
        "limitations": [
            "Open-label design may introduce bias.",
            "Predominantly UK population, limiting generalisability.",
        ],
        "clinical_bottom_line": (
            "Dexamethasone 6mg/day significantly reduces 28-day mortality "
            "in hospitalised Covid-19 patients requiring oxygen or mechanical ventilation. "
            "No benefit was observed in patients not requiring respiratory support."
        ),
        "evidence_level": "High — large, well-conducted RCT with pre-registered protocol.",
        "key_quote": "In the dexamethasone group, 28-day mortality was lower (22.9% vs. 25.7%; rate ratio 0.83; 95% CI 0.75-0.93; P<0.001).",
    }
    if overrides:
        base.update(overrides)
    return json.dumps(base)


# ── Input validation ──────────────────────────────────────────────────────

class TestInputValidation:
    @pytest.mark.parametrize("pmid", ["123", "33979150", "1"])
    def test_valid_pmids(self, pmid):
        assert validate_pmid(pmid) == pmid

    @pytest.mark.parametrize("bad", ["", "abc", "123456789", "-1", "12.34"])
    def test_invalid_pmids(self, bad):
        with pytest.raises(FetchError, match="Invalid PMID"):
            validate_pmid(bad)

    @pytest.mark.parametrize("doi", [
        "10.1056/NEJMoa2001017",
        "10.1016/j.jclinepi.2013.08.003",
        "10.1038/s41586-020-2012-7",
    ])
    def test_valid_dois(self, doi):
        result = validate_doi(doi)
        assert result.startswith("10.")

    @pytest.mark.parametrize("bad", ["", "not-a-doi", "11.1234/abc", "10./short"])
    def test_invalid_dois(self, bad):
        with pytest.raises(FetchError, match="Invalid DOI"):
            validate_doi(bad)

    def test_doi_url_prefix_stripped(self):
        result = validate_doi("https://doi.org/10.1056/NEJMoa2001017")
        assert result == "10.1056/NEJMoa2001017"

    def test_doi_colon_prefix_stripped(self):
        result = validate_doi("doi:10.1056/NEJMoa2001017")
        assert result == "10.1056/NEJMoa2001017"

    def test_classify_pmid(self):
        kind, val = classify_input("33979150")
        assert kind == "pmid" and val == "33979150"

    def test_classify_doi(self):
        kind, val = classify_input("10.1056/NEJMoa2001017")
        assert kind == "doi"

    def test_classify_invalid_raises(self):
        with pytest.raises(FetchError):
            classify_input("not-pmid-or-doi")


# ── XML Parsing ───────────────────────────────────────────────────────────

class TestXMLParsing:
    def _make_pubmed_xml(self, pmid="12345", title="Test Article",
                          abstract="This is the abstract.",
                          authors=None, journal="Test Journal",
                          year="2023") -> str:
        authors = authors or [("Smith", "A"), ("Jones", "B")]
        author_xml = "\n".join(
            f"<Author><LastName>{l}</LastName><Initials>{i}</Initials></Author>"
            for l, i in authors
        )
        return f"""<?xml version="1.0"?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>{pmid}</PMID>
      <Article>
        <Journal>
          <Title>{journal}</Title>
          <PubDate><Year>{year}</Year></PubDate>
        </Journal>
        <ArticleTitle>{title}</ArticleTitle>
        <Abstract>
          <AbstractText>{abstract}</AbstractText>
        </Abstract>
        <AuthorList>
          {author_xml}
        </AuthorList>
      </Article>
    </MedlineCitation>
    <PubmedData>
      <ArticleIdList>
        <ArticleId IdType="doi">10.1234/test.{pmid}</ArticleId>
      </ArticleIdList>
    </PubmedData>
  </PubmedArticle>
</PubmedArticleSet>"""

    def test_parse_standard_article(self):
        xml = self._make_pubmed_xml()
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=xml):
            article = fetch_article("12345")
        assert article.pmid == "12345"
        assert article.title == "Test Article"
        assert article.abstract == "This is the abstract."
        assert article.authors == ["Smith A", "Jones B"]
        assert article.year == "2023"

    def test_missing_article_raises(self):
        xml = '<?xml version="1.0"?><PubmedArticleSet></PubmedArticleSet>'
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=xml):
            with pytest.raises(FetchError, match="not found"):
                fetch_article("99999")

    def test_invalid_xml_raises(self):
        with patch("ebm_summarizer.fetcher._fetch_url", return_value="<not valid xml>>>"):
            with pytest.raises(FetchError, match="parse"):
                fetch_article("12345")

    def test_abstract_truncated_at_limit(self):
        long_abstract = "word " * 2000   # >8000 chars
        xml = self._make_pubmed_xml(abstract=long_abstract)
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=xml):
            article = fetch_article("12345")
        assert len(article.abstract) <= 8_000

    def test_no_abstract_sets_has_abstract_false(self):
        xml = self._make_pubmed_xml(abstract="")
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=xml):
            article = fetch_article("12345")
        assert not article.has_abstract


# ── DOI resolution ────────────────────────────────────────────────────────

class TestDOIResolution:
    def test_doi_resolves_to_pmid(self):
        mock_resp = json.dumps({"esearchresult": {"idlist": ["33979150"]}})
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=mock_resp):
            pmid = doi_to_pmid("10.1056/NEJMoa2021436")
        assert pmid == "33979150"

    def test_doi_not_found_raises(self):
        mock_resp = json.dumps({"esearchresult": {"idlist": []}})
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=mock_resp):
            with pytest.raises(FetchError, match="No PubMed record"):
                doi_to_pmid("10.9999/nonexistent")

    def test_doi_multiple_matches_raises(self):
        mock_resp = json.dumps({"esearchresult": {"idlist": ["111", "222"]}})
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=mock_resp):
            with pytest.raises(FetchError, match="multiple"):
                doi_to_pmid("10.1234/ambiguous")


# ── Summarizer ────────────────────────────────────────────────────────────

class TestSummarizer:
    def test_missing_api_key_raises(self, sample_article):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            with pytest.raises(SummarizerError, match="ANTHROPIC_API_KEY"):
                summarize(sample_article)

    def test_bad_api_key_prefix_raises(self, sample_article):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "openai-badkey"}):
            with pytest.raises(SummarizerError, match="valid Anthropic key"):
                summarize(sample_article)

    def test_no_abstract_raises(self):
        article = Article("99", "Title", "", [], "Journal", "2020")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with pytest.raises(SummarizerError, match="no abstract"):
                summarize(article)

    def test_full_summary_parses(self, sample_article):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api",
                       return_value=_make_api_json()):
                summary = summarize(sample_article)

        assert summary.pmid == "33979150"
        assert summary.study_design == "RCT"
        assert summary.statistical_significance == "Significant"
        assert len(summary.risk_of_bias_flags) == 6
        assert len(summary.limitations) == 2
        assert "dexamethasone" in summary.clinical_bottom_line.lower()

    def test_markdown_fences_stripped(self, sample_article):
        raw = "```json\n" + _make_api_json() + "\n```"
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api", return_value=raw):
                summary = summarize(sample_article)
        assert summary.study_design == "RCT"

    def test_invalid_json_response_raises(self, sample_article):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api", return_value="{{{BAD"):
                with pytest.raises(SummarizerError, match="parse"):
                    summarize(sample_article)

    def test_rob_concern_normalised(self, sample_article):
        bad_rob = _make_api_json({"risk_of_bias_flags": [
            {"domain": "Randomisation", "concern": "WEIRD_VALUE", "note": ""},
        ]})
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api", return_value=bad_rob):
                summary = summarize(sample_article)
        assert summary.risk_of_bias_flags[0].concern == "Unclear"

    def test_prompt_does_not_contain_api_key(self, sample_article):
        prompt = _build_prompt(sample_article)
        assert "sk-ant" not in prompt
        assert "ANTHROPIC_API_KEY" not in prompt


# ── Security ──────────────────────────────────────────────────────────────

class TestSecurity:
    def test_api_key_redacted_from_errors(self):
        key = "sk-ant-api03-ThisIsAFakeLongKey-XXXXX"
        msg = _redact(f"Request failed with key {key}")
        assert key not in msg
        assert "[REDACTED]" in msg

    def test_http_error_key_redacted(self, sample_article):
        import urllib.error
        fake_key = "sk-ant-api03-LeakedInHTTPBody-XXXXXXXX"

        class FakeHTTPError(urllib.error.HTTPError):
            def read(self):
                return json.dumps(
                    {"error": {"message": f"Auth failed for key {fake_key}"}}
                ).encode()

        err = FakeHTTPError("https://api.anthropic.com", 401, "Unauthorized", {}, None)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("urllib.request.urlopen", side_effect=err):
                with pytest.raises(SummarizerError) as exc_info:
                    from ebm_summarizer.summarizer import _call_api
                    _call_api("prompt", "sk-ant-fakekey")
        assert fake_key not in str(exc_info.value)

    def test_pmid_injection_rejected(self):
        """Shell/SQL injection characters in PMID must be rejected."""
        for evil in ["'; DROP TABLE--", "../../etc/passwd", "<script>", "1 OR 1=1"]:
            with pytest.raises(FetchError, match="Invalid PMID"):
                validate_pmid(evil)

    def test_doi_path_traversal_rejected(self):
        with pytest.raises(FetchError, match="Invalid DOI"):
            validate_doi("../../etc/passwd")

    def test_large_pubmed_response_capped(self):
        """Oversized PubMed XML should not crash the parser."""
        xml_header = '<?xml version="1.0"?><PubmedArticleSet></PubmedArticleSet>'
        huge = xml_header + " " * 600_000   # > 500k cap
        with patch("ebm_summarizer.fetcher._fetch_url", return_value=huge):
            # Should raise FetchError (no article found), not MemoryError
            with pytest.raises(FetchError):
                fetch_article("12345")

    def test_network_error_raises_fetch_error(self):
        import urllib.error
        with patch("urllib.request.urlopen",
                   side_effect=urllib.error.URLError("Connection refused")):
            with pytest.raises(FetchError, match="Network error"):
                from ebm_summarizer.fetcher import _fetch_url
                _fetch_url("https://eutils.ncbi.nlm.nih.gov", {"db": "pubmed"})


# ── Markdown export ───────────────────────────────────────────────────────

class TestMarkdownExport:
    def test_markdown_contains_key_fields(self, sample_article):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api",
                       return_value=_make_api_json()):
                summary = summarize(sample_article)
        md = render_markdown(summary)
        assert "PICO" in md
        assert "Clinical Bottom Line" in md
        assert "Risk of Bias" in md
        assert "33979150" in md
        assert "pubmed.ncbi.nlm.nih.gov" in md

    def test_markdown_no_api_key_in_output(self, sample_article):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-fakekey"}):
            with patch("ebm_summarizer.summarizer._call_api",
                       return_value=_make_api_json()):
                summary = summarize(sample_article)
        md = render_markdown(summary)
        assert "sk-ant" not in md


# ── Article model ─────────────────────────────────────────────────────────

class TestArticleModel:
    def test_citation_format(self, sample_article):
        cit = sample_article.citation
        assert "Horby" in cit
        assert "et al." in cit
        assert "2021" in cit
        assert "33979150" in cit

    def test_single_author_no_et_al(self):
        a = Article("1", "Title", "Abstract", ["Smith A"], "Journal", "2020")
        assert "et al." not in a.citation

    def test_has_abstract_true(self, sample_article):
        assert sample_article.has_abstract

    def test_has_abstract_false(self):
        a = Article("1", "Title", "   ", [], "J", "2020")
        assert not a.has_abstract
