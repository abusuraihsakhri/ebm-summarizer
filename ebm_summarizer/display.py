"""
ebm_summarizer.display
~~~~~~~~~~~~~~~~~~~~~~
Rich terminal rendering and Markdown export for EBM summaries.
"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich import box

from ebm_summarizer.summarizer import EBMSummary, RiskOfBiasFlag

console = Console()

# Concern → colour mapping
_ROB_COLOUR = {
    "low":      "green",
    "moderate": "yellow",
    "high":     "red",
    "unclear":  "dim",
}

def _rob_colour(concern: str) -> str:
    return _ROB_COLOUR.get(concern.lower(), "dim")


def render_summary(s: EBMSummary) -> None:
    """Print a full EBM summary to the terminal."""
    console.print()

    # ── Header ──────────────────────────────────────────────────────────
    console.print(Panel.fit(
        f"[bold cyan]{s.title}[/bold cyan]\n"
        f"[dim]{s.citation}[/dim]",
        border_style="cyan", box=box.DOUBLE, padding=(0, 2),
    ))
    console.print()

    # ── Key quote ────────────────────────────────────────────────────────
    if s.key_quote:
        console.print(Panel(
            f'[italic]"{s.key_quote}"[/italic]',
            border_style="dim", padding=(0, 2),
        ))
        console.print()

    # ── PICO ─────────────────────────────────────────────────────────────
    console.print(Rule("[bold cyan]PICO[/bold cyan]", style="cyan"))
    pico = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    pico.add_column("Label", style="bold", width=16)
    pico.add_column("Value")
    pico.add_row("[cyan]Population[/cyan]",   s.population   or "[dim]Not reported[/dim]")
    pico.add_row("[cyan]Intervention[/cyan]", s.intervention or "[dim]Not reported[/dim]")
    pico.add_row("[cyan]Comparator[/cyan]",   s.comparator   or "[dim]Not reported[/dim]")
    pico.add_row("[cyan]Outcome[/cyan]",      s.outcome      or "[dim]Not reported[/dim]")
    console.print(pico)

    # ── Study characteristics ─────────────────────────────────────────────
    console.print(Rule("[bold cyan]Study Characteristics[/bold cyan]", style="cyan"))
    chars = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    chars.add_column("Label", style="bold", width=16)
    chars.add_column("Value")
    chars.add_row("Design",      s.study_design or "[dim]—[/dim]")
    chars.add_row("Sample size", s.sample_size  or "[dim]Not reported[/dim]")
    chars.add_row("Follow-up",   s.follow_up    or "[dim]Not reported[/dim]")
    console.print(chars)

    # ── Results ──────────────────────────────────────────────────────────
    console.print(Rule("[bold cyan]Results[/bold cyan]", style="cyan"))
    res = Table(box=box.SIMPLE, show_header=False, expand=True, padding=(0, 1))
    res.add_column("Label", style="bold", width=16)
    res.add_column("Value")
    res.add_row("Main finding",   s.main_result              or "[dim]—[/dim]")
    res.add_row("Effect size",    s.effect_size              or "[dim]Not reported[/dim]")

    sig_colour = {"Significant": "green", "Not significant": "red",
                  "Mixed": "yellow"}.get(s.statistical_significance, "dim")
    res.add_row("Significance",
                f"[{sig_colour}]{s.statistical_significance or 'Not reported'}[/{sig_colour}]")
    console.print(res)

    # ── Risk of bias ──────────────────────────────────────────────────────
    if s.risk_of_bias_flags:
        console.print(Rule("[bold cyan]Risk of Bias[/bold cyan]", style="cyan"))
        rob = Table(box=box.SIMPLE_HEAVY, show_header=True,
                    header_style="bold white", expand=True)
        rob.add_column("Domain",  min_width=26)
        rob.add_column("Concern", width=10, justify="center")
        rob.add_column("Note",    min_width=36)
        for flag in s.risk_of_bias_flags:
            col = _rob_colour(flag.concern)
            rob.add_row(
                flag.domain,
                f"[{col}]{flag.concern}[/{col}]",
                flag.note or "[dim]—[/dim]",
            )
        console.print(rob)

    # ── Limitations ───────────────────────────────────────────────────────
    if s.limitations:
        console.print(Rule("[bold cyan]Limitations[/bold cyan]", style="cyan"))
        for lim in s.limitations:
            console.print(f"  [dim]•[/dim] {lim}")
        console.print()

    # ── Clinical bottom line ──────────────────────────────────────────────
    console.print(Rule("[bold green]Clinical Bottom Line[/bold green]", style="green"))
    console.print(Panel(
        s.clinical_bottom_line or "[dim]Not determined[/dim]",
        border_style="green", padding=(0, 2),
    ))

    # ── Evidence level ───────────────────────────────────────────────────
    ev_colour = {
        "high": "green", "moderate": "yellow",
        "low": "orange1", "very low": "red",
    }.get(s.evidence_level.split()[0].lower() if s.evidence_level else "", "dim")

    console.print(
        f"  [bold]Evidence level:[/bold] [{ev_colour}]{s.evidence_level}[/{ev_colour}]"
    )
    console.print()
    console.print(
        f"  [dim]PubMed: https://pubmed.ncbi.nlm.nih.gov/{s.pmid}/[/dim]"
    )
    console.print()


def render_markdown(s: EBMSummary) -> str:
    """Render an EBM summary as a Markdown string."""
    lines: list[str] = []

    lines.append(f"# EBM Summary: {s.title}\n")
    lines.append(f"**Citation:** {s.citation}")
    if s.pmid:
        lines.append(f"**PubMed:** https://pubmed.ncbi.nlm.nih.gov/{s.pmid}/\n")

    if s.key_quote:
        lines.append(f"> *\"{s.key_quote}\"*\n")

    lines.append("## PICO\n")
    lines.append(f"| Element | Detail |")
    lines.append(f"|---------|--------|")
    lines.append(f"| **Population** | {s.population or '—'} |")
    lines.append(f"| **Intervention** | {s.intervention or '—'} |")
    lines.append(f"| **Comparator** | {s.comparator or '—'} |")
    lines.append(f"| **Outcome** | {s.outcome or '—'} |")

    lines.append("\n## Study Characteristics\n")
    lines.append(f"| | |")
    lines.append(f"|---|---|")
    lines.append(f"| **Design** | {s.study_design or '—'} |")
    lines.append(f"| **Sample size** | {s.sample_size or '—'} |")
    lines.append(f"| **Follow-up** | {s.follow_up or '—'} |")

    lines.append("\n## Results\n")
    lines.append(f"| | |")
    lines.append(f"|---|---|")
    lines.append(f"| **Main finding** | {s.main_result or '—'} |")
    lines.append(f"| **Effect size** | {s.effect_size or '—'} |")
    lines.append(f"| **Significance** | {s.statistical_significance or '—'} |")

    if s.risk_of_bias_flags:
        lines.append("\n## Risk of Bias\n")
        lines.append("| Domain | Concern | Note |")
        lines.append("|--------|---------|------|")
        for flag in s.risk_of_bias_flags:
            lines.append(f"| {flag.domain} | {flag.concern} | {flag.note or '—'} |")

    if s.limitations:
        lines.append("\n## Limitations\n")
        for lim in s.limitations:
            lines.append(f"- {lim}")

    lines.append(f"\n## Clinical Bottom Line\n")
    lines.append(f"{s.clinical_bottom_line or '—'}\n")
    lines.append(f"**Evidence level:** {s.evidence_level or '—'}\n")

    lines.append("---")
    lines.append(
        "*Generated by [ebm-summarizer](https://github.com/your-username/ebm-summarizer)*"
    )
    return "\n".join(lines)
