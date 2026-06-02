"""
ebm_summarizer.cli
~~~~~~~~~~~~~~~~~~
CLI entry point for ebm-summarizer.

Usage:
    ebm-summarizer 33979150
    ebm-summarizer 10.1056/NEJMoa2001017
    ebm-summarizer 33979150 --export summary.md
    ebm-summarizer --batch pmids.txt --export-dir ./summaries/
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

import click
from rich.console import Console

from ebm_summarizer.fetcher import fetch_by_input, FetchError
from ebm_summarizer.summarizer import summarize, SummarizerError
from ebm_summarizer.display import render_summary, render_markdown, console

# Max IDs in a batch file
MAX_BATCH = 50


@click.command(name="ebm-summarizer")
@click.argument("identifier", required=False)
@click.option("--export", "-e",
              type=click.Path(dir_okay=False, writable=True),
              default=None,
              help="Export summary to a Markdown file.")
@click.option("--batch", "-b",
              type=click.Path(exists=True, dir_okay=False),
              default=None,
              help="Path to a text file with one PMID or DOI per line (max 50).")
@click.option("--export-dir", "-d",
              type=click.Path(file_okay=False, writable=True),
              default=None,
              help="Directory for batch export (one .md file per article).")
@click.option("--quiet", "-q", is_flag=True, default=False,
              help="Suppress terminal output (use with --export or --export-dir).")
def cli(
    identifier: Optional[str],
    export: Optional[str],
    batch: Optional[str],
    export_dir: Optional[str],
    quiet: bool,
) -> None:
    """
    Generate a structured EBM summary from a PubMed article.

    IDENTIFIER can be a PMID (e.g. 33979150) or a DOI (e.g. 10.1056/NEJMoa2001017).

    \b
    Requires: ANTHROPIC_API_KEY environment variable.

    \b
    Examples:
      ebm-summarizer 33979150
      ebm-summarizer 10.1056/NEJMoa2001017 --export summary.md
      ebm-summarizer --batch pmids.txt --export-dir ./summaries/
    """

    # ── Validate argument combinations ────────────────────────────────────
    if batch and identifier:
        console.print("[red]ERROR:[/red] Use either IDENTIFIER or --batch, not both.")
        raise SystemExit(1)

    if not batch and not identifier:
        console.print(
            "[red]ERROR:[/red] Provide a PMID/DOI or use --batch.\n"
            "  ebm-summarizer 33979150\n"
            "  ebm-summarizer --batch pmids.txt"
        )
        raise SystemExit(1)

    if export_dir and not batch:
        console.print("[yellow]⚠[/yellow] --export-dir is for batch mode. "
                      "Use --export for single articles.")

    # ── Single article mode ───────────────────────────────────────────────
    if identifier:
        _process_one(identifier, export, quiet)
        return

    # ── Batch mode ────────────────────────────────────────────────────────
    batch_path = Path(batch)  # type: ignore[arg-type]
    try:
        lines = batch_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        console.print(f"[red]ERROR:[/red] Cannot read batch file: {exc}")
        raise SystemExit(1)

    ids = [l.strip() for l in lines if l.strip() and not l.strip().startswith("#")]

    if not ids:
        console.print("[red]ERROR:[/red] Batch file contains no valid IDs.")
        raise SystemExit(1)

    if len(ids) > MAX_BATCH:
        console.print(
            f"[red]ERROR:[/red] Batch file contains {len(ids)} IDs. "
            f"Maximum is {MAX_BATCH}."
        )
        raise SystemExit(1)

    out_dir: Optional[Path] = None
    if export_dir:
        out_dir = Path(export_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

    console.print(f"\n[dim]Processing {len(ids)} articles…[/dim]\n")
    success = 0
    failed  = 0

    for i, raw_id in enumerate(ids, 1):
        console.print(f"[dim][{i}/{len(ids)}][/dim] {raw_id}")
        export_path: Optional[str] = None
        if out_dir:
            safe_name = raw_id.replace("/", "_").replace(".", "_")
            export_path = str(out_dir / f"{safe_name}.md")

        ok = _process_one(raw_id, export_path, quiet=True, show_label=False)
        if ok:
            success += 1
            if export_path:
                console.print(f"  [green]✓[/green] Saved → {export_path}")
        else:
            failed += 1

        # Respect NCBI rate limit between batch fetches
        if i < len(ids):
            time.sleep(0.5)

    console.print(
        f"\n[bold]Batch complete:[/bold] {success} succeeded, {failed} failed.\n"
    )


def _process_one(
    raw_id: str,
    export_path: Optional[str],
    quiet: bool,
    show_label: bool = True,
) -> bool:
    """
    Fetch + summarise one article. Returns True on success.
    """
    try:
        if show_label:
            console.print(f"\n[dim]Fetching '{raw_id}' from PubMed…[/dim]")
        article = fetch_by_input(raw_id)
    except FetchError as exc:
        console.print(f"[red]Fetch error:[/red] {exc}")
        return False

    if show_label:
        console.print(f"[dim]Summarising with Claude…[/dim]\n")

    try:
        summary = summarize(article)
    except SummarizerError as exc:
        console.print(f"[red]Summarizer error:[/red] {exc}")
        return False

    if not quiet:
        render_summary(summary)

    if export_path:
        md = render_markdown(summary)
        try:
            Path(export_path).write_text(md, encoding="utf-8")
            if not quiet:
                console.print(f"[green]✓[/green] Exported to [bold]{export_path}[/bold]")
        except OSError as exc:
            console.print(f"[red]Export error:[/red] {exc}")
            return False

    return True


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
