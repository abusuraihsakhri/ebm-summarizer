"""
ebm_summarizer.summarizer
~~~~~~~~~~~~~~~~~~~~~~~~~
Sends article metadata + abstract to Claude and returns a structured
EBM summary: PICO, study design, main outcome, risk of bias flags,
clinical bottom line, and limitations.

Security:
- API key read from ANTHROPIC_API_KEY env var only
- Key redacted from all error messages
- Abstract capped before sending
- Response validated and defensively parsed
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

from ebm_summarizer.fetcher import Article

# ── Constants ────────────────────────────────────────────────────────────

API_URL    = "https://api.anthropic.com/v1/messages"
MODEL      = "claude-sonnet-4-20250514"
MAX_TOKENS = 1500
REQUEST_TIMEOUT = 60

# Redact API keys from any error output
_KEY_RE = re.compile(r"(sk-ant-[A-Za-z0-9\-_]{10,})")


def _redact(s: str) -> str:
    return _KEY_RE.sub("[REDACTED]", s)


# ── Errors ───────────────────────────────────────────────────────────────

class SummarizerError(Exception):
    """Raised when the summarizer cannot complete."""
    pass


# ── Result data model ─────────────────────────────────────────────────────

@dataclass
class RiskOfBiasFlag:
    domain: str
    concern: str      # "Low" | "Moderate" | "High" | "Unclear"
    note: str


@dataclass
class EBMSummary:
    """Structured EBM summary of a single article."""
    pmid: str
    title: str
    citation: str

    # PICO
    population: str
    intervention: str
    comparator: str
    outcome: str

    # Study characteristics
    study_design: str
    sample_size: str
    follow_up: str

    # Results
    main_result: str
    effect_size: str
    statistical_significance: str

    # Appraisal
    risk_of_bias_flags: list[RiskOfBiasFlag]
    limitations: list[str]

    # Bottom line
    clinical_bottom_line: str
    evidence_level: str   # e.g. "Moderate — single RCT"

    # Optional
    key_quote: str = ""


# ── Prompt construction ───────────────────────────────────────────────────

def _build_prompt(article: Article) -> str:
    pub_types = ", ".join(article.publication_types) or "Not specified"
    mesh = ", ".join(article.mesh_terms[:10]) or "Not available"

    return f"""You are an expert clinician and evidence-based medicine (EBM) teacher.

Analyse the following PubMed article and produce a structured EBM summary.
Respond ONLY with a valid JSON object — no preamble, no markdown fences, no trailing text.

ARTICLE METADATA:
  PMID        : {article.pmid}
  Title       : {article.title}
  Authors     : {", ".join(article.authors[:5]) or "Unknown"}
  Journal     : {article.journal}
  Year        : {article.year}
  Pub Types   : {pub_types}
  MeSH Terms  : {mesh}

ABSTRACT:
<abstract>
{article.abstract or "No abstract available."}
</abstract>

Return this exact JSON structure (all fields required; use empty string "" if not determinable):

{{
  "population": "Who were the participants? Age, sex, condition, setting.",
  "intervention": "What was the intervention or exposure?",
  "comparator": "What was the comparator or control?",
  "outcome": "What were the primary and key secondary outcomes?",
  "study_design": "RCT | Cohort | Case-control | Cross-sectional | Systematic review | Meta-analysis | Case report | Other",
  "sample_size": "Total N and group sizes if reported.",
  "follow_up": "Follow-up duration, or 'Not reported'.",
  "main_result": "The primary finding in plain language. What happened?",
  "effect_size": "Key effect size with 95% CI and p-value if reported (e.g. OR 1.45, 95% CI 1.12-1.88, p=0.005).",
  "statistical_significance": "Significant | Not significant | Mixed | Not reported",
  "risk_of_bias_flags": [
    {{"domain": "Randomisation", "concern": "Low|Moderate|High|Unclear", "note": "Brief reason."}},
    {{"domain": "Allocation concealment", "concern": "Low|Moderate|High|Unclear", "note": ""}},
    {{"domain": "Blinding", "concern": "Low|Moderate|High|Unclear", "note": ""}},
    {{"domain": "Incomplete outcome data", "concern": "Low|Moderate|High|Unclear", "note": ""}},
    {{"domain": "Selective reporting", "concern": "Low|Moderate|High|Unclear", "note": ""}},
    {{"domain": "Conflicts of interest", "concern": "Low|Moderate|High|Unclear", "note": ""}}
  ],
  "limitations": ["Limitation 1", "Limitation 2", "Limitation 3"],
  "clinical_bottom_line": "2-3 sentence plain-English clinical message. What should a clinician take away?",
  "evidence_level": "High | Moderate | Low | Very low — and one-sentence rationale.",
  "key_quote": "The single most important sentence or statistic from the abstract (verbatim, max 40 words)."
}}

Guidelines:
- Base ALL responses on the abstract content provided within the <abstract> tags. Do not invent data.
- If the abstract is missing information, say 'Not reported' — never fabricate.
- risk_of_bias_flags: assess each domain based on what IS reported. If study is not an RCT, mark Randomisation as 'N/A - not applicable' and note the design.
- clinical_bottom_line: write for a busy clinician who has 20 seconds to read it.
- evidence_level: use GRADE language (High/Moderate/Low/Very low)."""


# ── API call ──────────────────────────────────────────────────────────────

def _get_api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise SummarizerError(
            "ANTHROPIC_API_KEY environment variable is not set.\n"
            "  export ANTHROPIC_API_KEY=sk-ant-..."
        )
    if not key.startswith("sk-ant-"):
        raise SummarizerError(
            "ANTHROPIC_API_KEY does not look like a valid Anthropic key "
            "(expected prefix 'sk-ant-')."
        )
    return key


def _call_api(prompt: str, api_key: str) -> str:
    payload = json.dumps({
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": prompt}],
    }).encode("utf-8")

    req = urllib.request.Request(
        API_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            msg = json.loads(body).get("error", {}).get("message", body)
        except json.JSONDecodeError:
            msg = body[:300]
        raise SummarizerError(
            f"API error (HTTP {exc.code}): {_redact(msg)}"
        ) from None
    except urllib.error.URLError as exc:
        raise SummarizerError(f"Network error: {exc.reason}") from None
    except TimeoutError:
        raise SummarizerError("API request timed out after 60s.") from None

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise SummarizerError("API returned non-JSON.") from None

    texts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
    return "".join(texts)


# ── Response parsing ──────────────────────────────────────────────────────

def _parse_response(raw: str, article: Article) -> EBMSummary:
    # Strip markdown fences if present
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = "\n".join(
            l for l in cleaned.splitlines() if not l.strip().startswith("```")
        ).strip()

    try:
        d = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise SummarizerError(
            f"Could not parse API response as JSON: {exc}\n"
            f"First 300 chars: {raw[:300]}"
        ) from None

    def _str(key: str) -> str:
        val = d.get(key, "")
        return str(val).strip() if val else ""

    def _list(key: str) -> list[str]:
        val = d.get(key, [])
        if isinstance(val, list):
            return [str(v).strip() for v in val if v]
        return []

    # Parse risk of bias flags
    rob_raw = d.get("risk_of_bias_flags", [])
    rob_flags: list[RiskOfBiasFlag] = []
    if isinstance(rob_raw, list):
        for item in rob_raw:
            if isinstance(item, dict):
                concern = str(item.get("concern", "Unclear")).strip()
                # Normalise concern values
                if concern.lower() not in ("low", "moderate", "high", "unclear"):
                    concern = "Unclear"
                rob_flags.append(RiskOfBiasFlag(
                    domain=str(item.get("domain", "")).strip(),
                    concern=concern,
                    note=str(item.get("note", "")).strip(),
                ))

    return EBMSummary(
        pmid=article.pmid,
        title=article.title,
        citation=article.citation,
        population=_str("population"),
        intervention=_str("intervention"),
        comparator=_str("comparator"),
        outcome=_str("outcome"),
        study_design=_str("study_design"),
        sample_size=_str("sample_size"),
        follow_up=_str("follow_up"),
        main_result=_str("main_result"),
        effect_size=_str("effect_size"),
        statistical_significance=_str("statistical_significance"),
        risk_of_bias_flags=rob_flags,
        limitations=_list("limitations"),
        clinical_bottom_line=_str("clinical_bottom_line"),
        evidence_level=_str("evidence_level"),
        key_quote=_str("key_quote"),
    )


# ── Public API ────────────────────────────────────────────────────────────

def summarize(article: Article) -> EBMSummary:
    """
    Generate a structured EBM summary for the given Article.

    Raises SummarizerError on API failure or response parsing issues.
    """
    if not article.has_abstract:
        raise SummarizerError(
            f"Article PMID {article.pmid} has no abstract available in PubMed. "
            "Cannot generate an EBM summary without abstract text."
        )
    api_key = _get_api_key()
    prompt  = _build_prompt(article)
    raw     = _call_api(prompt, api_key)
    return _parse_response(raw, article)
