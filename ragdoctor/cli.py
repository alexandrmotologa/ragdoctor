"""Rich CLI entrypoint for local RAG knowledge-rot audits and A/B chunking tests."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ragdoctor.chunker import load_corpus_from_directory, parse_queries_bytes
from ragdoctor.engine import (
    build_ci_eval_json,
    load_sample_dataset,
    query_corpus_interactive,
    render_patched_markdown,
    run_full_audit,
)
from ragdoctor.models import AuditRequest, ChunkConfig
from ragdoctor.retriever import run_ab_simulation
from ragdoctor.security import SecurityValidationError

app = typer.Typer(
    name="ragdoctor",
    help="Production RAG knowledge-rot auditor: contradiction detector, dead-chunk analyzer, and A/B chunking simulator.",
    no_args_is_help=True,
)
console = Console()


def _load_docs_and_queries(corpus: Path | None, queries: Path | None):
    if corpus is None:
        docs, sample_queries = load_sample_dataset()
        corpus_label = "sample_corpus (14 docs)"
    else:
        docs = [
            d
            for d in load_corpus_from_directory(corpus)
            if queries is None or d.filename != queries.name
        ]
        sample_queries = []
        corpus_label = corpus.name

    if queries is not None:
        resolved_q = queries.resolve()
        if not resolved_q.exists() or not resolved_q.is_file():
            raise SecurityValidationError(f"Query log file not found: {queries}")
        loaded_queries = parse_queries_bytes(resolved_q.read_bytes(), resolved_q.name)
    else:
        loaded_queries = sample_queries

    return corpus_label, docs, loaded_queries


@app.command()
def scan(
    corpus: Annotated[
        Path | None,
        typer.Option(
            "--corpus",
            "-c",
            help="Directory containing MD/TXT/JSON/CSV knowledge documents. Uses bundled sample corpus if omitted.",
        ),
    ] = None,
    queries: Annotated[
        Path | None,
        typer.Option("--queries", "-q", help="Production query log file (JSON or CSV)."),
    ] = None,
    chunk_tokens: Annotated[int, typer.Option("--chunk-tokens", min=32, max=2048)] = 96,
    overlap_tokens: Annotated[int, typer.Option("--overlap-tokens", min=0, max=512)] = 0,
    header_prefixed: Annotated[bool, typer.Option("--header-prefixed")] = False,
    min_score: Annotated[float, typer.Option("--min-score", min=0.05, max=0.95)] = 0.38,
    top_k: Annotated[int, typer.Option("--top-k", min=1, max=20)] = 5,
    json_out: Annotated[
        Path | None, typer.Option("--json-out", help="Write CI evaluation JSON artifact.")
    ] = None,
) -> None:
    """Scan a knowledge corpus for contradictions, dead chunks, and query coverage gaps."""
    try:
        corpus_label, docs, loaded_queries = _load_docs_and_queries(corpus, queries)
        summary = run_full_audit(
            AuditRequest(
                corpus_name=corpus_label,
                documents=docs,
                queries=loaded_queries,
                min_coverage_score=min_score,
                top_k=top_k,
                chunk_config=ChunkConfig(
                    name=f"{chunk_tokens}/{overlap_tokens}",
                    chunk_tokens=chunk_tokens,
                    overlap_tokens=overlap_tokens,
                    header_prefixed=header_prefixed,
                ),
            )
        )
    except (SecurityValidationError, ValueError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    score_color = "green" if summary.health_score >= 80 else ("yellow" if summary.health_score >= 60 else "red")
    console.print(
        Panel.fit(
            f"[bold]RAG Health Score:[/bold] [{score_color}]{summary.health_score:.1f} / 100[/{score_color}]   "
            f"[bold]Docs:[/bold] {summary.doc_count}   "
            f"[bold]Chunks:[/bold] {summary.chunk_count}   "
            f"[bold]Dead Chunks:[/bold] {summary.dead_chunk_count} ({summary.dead_chunk_ratio:.1f}%)   "
            f"[bold]Contradictions:[/bold] {summary.contradiction_count}   "
            f"[bold]Coverage Gaps:[/bold] {summary.coverage_gap_count}/{summary.query_count}",
            title=f"ragdoctor Audit :: {summary.corpus_name}",
            border_style="cyan",
        )
    )

    if summary.contradictions:
        ctable = Table(title="Cross-Document Contradictions", box=box.ROUNDED, show_lines=True, expand=True)
        ctable.add_column("ID", style="dim", width=15)
        ctable.add_column("Sev", width=7)
        ctable.add_column("Type", width=20)
        ctable.add_column("Doc A", ratio=2)
        ctable.add_column("Doc B", ratio=2)
        ctable.add_column("Evidence", ratio=2)
        for c in summary.contradictions:
            sev_style = "bold red" if c.severity.value == "HIGH" else ("yellow" if c.severity.value == "MEDIUM" else "cyan")
            ctable.add_row(
                c.conflict_id,
                f"[{sev_style}]{c.severity.value}[/{sev_style}]",
                c.conflict_type.value,
                f"{c.doc_a}:L{c.doc_a_line}\n[dim]{c.doc_a_quote[:95]}[/dim]",
                f"{c.doc_b}:L{c.doc_b_line}\n[dim]{c.doc_b_quote[:95]}[/dim]",
                c.evidence_summary,
            )
        console.print(ctable)

    if summary.coverage_gaps:
        gtable = Table(title="Top Query Coverage Gaps (Below Threshold)", box=box.SIMPLE_HEAVY)
        gtable.add_column("Cluster", style="magenta", no_wrap=True)
        gtable.add_column("Best Score", justify="right", no_wrap=True)
        gtable.add_column("Freq", justify="right", no_wrap=True)
        gtable.add_column("Query")
        for gap in summary.coverage_gaps[:10]:
            gtable.add_row(gap.intent_cluster, f"{gap.best_score:.3f}", str(gap.frequency), gap.query)
        console.print(gtable)

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(build_ci_eval_json(summary), encoding="utf-8")
        console.print(f"[green]Wrote CI evaluation JSON to {json_out}[/green]")


@app.command("ab-test")
def ab_test(
    corpus: Annotated[Path | None, typer.Option("--corpus", "-c")] = None,
    queries: Annotated[Path | None, typer.Option("--queries", "-q")] = None,
    a_tokens: Annotated[int, typer.Option("--a-tokens")] = 96,
    a_overlap: Annotated[int, typer.Option("--a-overlap")] = 0,
    b_tokens: Annotated[int, typer.Option("--b-tokens")] = 256,
    b_overlap: Annotated[int, typer.Option("--b-overlap")] = 64,
    b_headers: Annotated[bool, typer.Option("--b-headers/--no-b-headers")] = True,
    top_k: Annotated[int, typer.Option("--top-k")] = 5,
    json_out: Annotated[Path | None, typer.Option("--json-out", help="Write A/B metrics JSON artifact.")] = None,
) -> None:
    """Compare two chunking configurations on Recall@3, Recall@5, MRR, and Dead-Chunk Ratio."""
    try:
        corpus_label, docs, loaded_queries = _load_docs_and_queries(corpus, queries)
        if not loaded_queries:
            console.print("[red]At least one query log entry is required for A/B simulation.[/red]")
            raise typer.Exit(code=1)
        result = run_ab_simulation(
            documents=docs,
            queries=loaded_queries,
            config_a=ChunkConfig(name=f"Config A ({a_tokens}/{a_overlap})", chunk_tokens=a_tokens, overlap_tokens=a_overlap, header_prefixed=False),
            config_b=ChunkConfig(name=f"Config B ({b_tokens}/{b_overlap}{'+Hdr' if b_headers else ''})", chunk_tokens=b_tokens, overlap_tokens=b_overlap, header_prefixed=b_headers),
            top_k=top_k,
        )
    except (SecurityValidationError, ValueError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"A/B Chunking Simulation :: {corpus_label}", box=box.ROUNDED)
    table.add_column("Metric", style="bold")
    table.add_column(result.strategy_a.config.name, justify="right")
    table.add_column(result.strategy_b.config.name, justify="right")
    table.add_column("Delta (B - A)", justify="right")

    table.add_row("Total Chunks", str(result.strategy_a.chunk_count), str(result.strategy_b.chunk_count), f"{result.strategy_b.chunk_count - result.strategy_a.chunk_count:+d}")
    table.add_row("Dead Chunk Ratio", f"{result.strategy_a.dead_chunk_ratio:.1f}%", f"{result.strategy_b.dead_chunk_ratio:.1f}%", f"{result.dead_chunk_ratio_delta:+.1f}%")
    table.add_row("Recall@3", f"{result.strategy_a.recall_at_3:.1f}%", f"{result.strategy_b.recall_at_3:.1f}%", f"{result.strategy_b.recall_at_3 - result.strategy_a.recall_at_3:+.1f}%")
    table.add_row("Recall@5", f"{result.strategy_a.recall_at_5:.1f}%", f"{result.strategy_b.recall_at_5:.1f}%", f"{result.recall_at_5_delta:+.1f}%")
    table.add_row("MRR", f"{result.strategy_a.mrr:.4f}", f"{result.strategy_b.mrr:.4f}", f"{result.mrr_delta:+.4f}")

    console.print(table)
    console.print(f"[bold cyan]Recommended Strategy:[/bold cyan] {result.recommended} ({result.rationale})")

    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        console.print(f"[green]Wrote A/B simulation JSON to {json_out}[/green]")


@app.command("query")
def query_cmd(
    question: Annotated[str, typer.Argument(help="Search query to run against the corpus.")],
    corpus: Annotated[Path | None, typer.Option("--corpus", "-c")] = None,
    chunk_tokens: Annotated[int, typer.Option("--chunk-tokens", min=32, max=2048)] = 96,
    overlap_tokens: Annotated[int, typer.Option("--overlap-tokens", min=0, max=512)] = 0,
    header_prefixed: Annotated[bool, typer.Option("--header-prefixed")] = False,
    top_k: Annotated[int, typer.Option("--top-k", min=1, max=20)] = 5,
) -> None:
    """Run an interactive BM25 + TF-IDF cosine lookup against the corpus."""
    try:
        corpus_label, docs, _ = _load_docs_and_queries(corpus, None)
        hits = query_corpus_interactive(
            documents=docs,
            query_text=question,
            config=ChunkConfig(
                name=f"{chunk_tokens}/{overlap_tokens}",
                chunk_tokens=chunk_tokens,
                overlap_tokens=overlap_tokens,
                header_prefixed=header_prefixed,
            ),
            top_k=top_k,
        )
    except (SecurityValidationError, ValueError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    qtable = Table(title=f"Top-{top_k} Retrieval Hits :: {corpus_label}", box=box.ROUNDED, show_lines=True, expand=True)
    qtable.add_column("Rank", width=5, justify="right")
    qtable.add_column("Score", width=8, justify="right")
    qtable.add_column("Document / Section", ratio=2)
    qtable.add_column("Snippet", ratio=3)
    for idx, hit in enumerate(hits, start=1):
        score_color = "green" if hit.score >= 0.38 else "red"
        qtable.add_row(
            str(idx),
            f"[{score_color}]{hit.score:.3f}[/{score_color}]",
            f"{hit.doc_id} (L{hit.start_line}-{hit.end_line})\n[dim]{hit.section_heading}[/dim]",
            hit.snippet,
        )
    console.print(qtable)


@app.command("export-patch")
def export_patch(
    corpus: Annotated[Path | None, typer.Option("--corpus", "-c")] = None,
    queries: Annotated[Path | None, typer.Option("--queries", "-q")] = None,
    out_dir: Annotated[Path, typer.Option("--out-dir", "-o")] = Path("./out_patches"),
) -> None:
    """Export reconciled Markdown patch guide and CI JSON evaluation report."""
    try:
        corpus_label, docs, loaded_queries = _load_docs_and_queries(corpus, queries)
        summary = run_full_audit(
            AuditRequest(corpus_name=corpus_label, documents=docs, queries=loaded_queries)
        )
    except (SecurityValidationError, ValueError) as exc:
        console.print(f"[bold red]Error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "reconciled_patches.md"
    json_path = out_dir / "ragdoctor_eval.json"

    md_path.write_text(render_patched_markdown(summary), encoding="utf-8")
    json_path.write_text(build_ci_eval_json(summary), encoding="utf-8")

    console.print(
        Panel.fit(
            f"[green]Exported reconciliation files for {corpus_label}[/green]\n"
            f"- Markdown Patch Guide: {md_path}\n"
            f"- CI Eval JSON: {json_path}",
            title="ragdoctor export-patch",
        )
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
