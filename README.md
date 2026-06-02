# 🔬 ebm-summarizer

> Structured EBM summaries from any PubMed article — PICO, risk of bias, clinical bottom line — in seconds.

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Parsing a paper for evidence-based practice takes 20 minutes. **ebm-summarizer** takes a PMID or DOI, fetches the abstract from PubMed, and returns a structured clinical appraisal — PICO, study design, effect size, risk of bias flags, limitations, and a plain-English bottom line — powered by Claude.

---

## Features

- ✅ **Accepts PMID or DOI** — auto-resolves DOI → PMID via PubMed
- 📋 **Full PICO extraction** — Population, Intervention, Comparator, Outcome
- ⚖️ **Risk of bias flags** — 6 domains with Low / Moderate / High / Unclear
- 💬 **Clinical bottom line** — plain English for a busy clinician
- 📊 **GRADE evidence level** — High / Moderate / Low / Very low
- 📄 **Markdown export** — `--export summary.md`
- 📦 **Batch mode** — process a list of PMIDs/DOIs from a file
- 🔒 **Secure** — API key via env var only, redacted from all errors, inputs regex-validated

---

## Installation

```bash
pip install ebm-summarizer
```

From source:
```bash
git clone https://github.com/your-username/ebm-summarizer
cd ebm-summarizer
pip install -e .
```

**Requirements:** Python 3.10+ | `click` | `rich` | Anthropic API key

---

## Setup

```bash
export ANTHROPIC_API_KEY=sk-ant-...

# Optional: higher PubMed rate limit (10 req/s vs 3 req/s)
export NCBI_API_KEY=your-ncbi-key
```

---

## Usage

### Single PMID

```bash
ebm-summarizer 33979150
```

### Single DOI

```bash
ebm-summarizer 10.1056/NEJMoa2021436
```

### Export to Markdown

```bash
ebm-summarizer 33979150 --export summary.md
```

### Batch mode (file with one ID per line)

```bash
ebm-summarizer --batch pmids.txt --export-dir ./summaries/
```

**`pmids.txt`:**
```
# Lines starting with # are ignored
33979150
10.1056/NEJMoa2001017
34741163
```

---

## Example Output

```
╔══════════════════════════════════════════════════════════════╗
║  Dexamethasone in Hospitalized Patients with Covid-19        ║
║  Horby P et al. N Engl J Med 2021. PMID: 33979150           ║
╚══════════════════════════════════════════════════════════════╝

> "28-day mortality was lower (22.9% vs. 25.7%; rate ratio 0.83; 95% CI 0.75–0.93; P<0.001)"

──────────────────────── PICO ────────────────────────
Population    Hospitalised adults with Covid-19 requiring respiratory support
Intervention  Dexamethasone 6mg once daily for up to 10 days
Comparator    Usual care
Outcome       28-day all-cause mortality

────────────────── Study Characteristics ─────────────
Design        RCT
Sample size   6425 patients (2104 dexamethasone, 4321 usual care)
Follow-up     28 days

───────────────────────── Results ────────────────────
Main finding  Dexamethasone significantly reduced 28-day mortality
Effect size   Rate ratio 0.83, 95% CI 0.75–0.93, P<0.001
Significance  Significant

──────────────────── Risk of Bias ───────────────────
Domain                   Concern    Note
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Randomisation            Low        Adequate randomisation
Allocation concealment   Low        Centralised allocation
Blinding                 High       Open-label trial
Incomplete outcome data  Low        
Selective reporting      Low        
Conflicts of interest    Low        

──────────────────── Clinical Bottom Line ────────────
Dexamethasone 6mg/day significantly reduces 28-day mortality in
hospitalised Covid-19 patients requiring oxygen or mechanical
ventilation. No benefit was observed in patients not requiring
respiratory support. This is now standard of care globally.

Evidence level: High — large, well-conducted RCT
```

---

## Options Reference

| Flag | Short | Description |
|------|-------|-------------|
| `IDENTIFIER` | | PMID (e.g. `33979150`) or DOI (e.g. `10.1056/NEJMoa2021436`) |
| `--export` | `-e` | Export summary to Markdown file |
| `--batch` | `-b` | Text file with one PMID/DOI per line (max 50) |
| `--export-dir` | `-d` | Directory for batch Markdown exports |
| `--quiet` | `-q` | Suppress terminal output (use with export) |

---

## Project Structure

```
ebm-summarizer/
├── ebm_summarizer/
│   ├── __init__.py
│   ├── fetcher.py      # PubMed E-utilities fetch + DOI resolution
│   ├── summarizer.py   # Claude API call + structured response parsing
│   ├── display.py      # Rich terminal rendering + Markdown export
│   └── cli.py          # Click CLI (single + batch mode)
├── tests/
│   └── test_ebm_summarizer.py
├── pyproject.toml
├── LICENSE
└── README.md
```

---

## Running Tests

```bash
pip install pytest
pytest tests/
```

Tests use mocked PubMed and API responses — no network calls, no charges.

---

## Security Notes

- `ANTHROPIC_API_KEY` read from environment only — never CLI args or files
- Key redacted from all error messages via regex
- PMID validated against `^\d{1,8}$` — rejects injection attempts
- DOI validated against `^10\.\d{4,}` pattern before any network call
- PubMed XML responses capped at 500 KB before parsing
- Abstracts capped at 8,000 characters before sending to Claude API
- Batch files limited to 50 IDs maximum

---

## License

MIT — see [LICENSE](LICENSE)

---

*Built by [Abu Suraih](https://github.com/your-username) · Part of the MedStats open-source toolkit*
