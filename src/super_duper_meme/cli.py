from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console

from super_duper_meme.analysis.cohort import aggregate
from super_duper_meme.analysis.schemas import RunMetadata, TraderRow
from super_duper_meme.ai.analyst import run_analyst
from super_duper_meme.config import (
    DEFAULT_CACHE_DIR,
    DEFAULT_MODEL,
    DEFAULT_OUTPUT_DIR,
    PERIOD_TO_DAYS,
    Metric,
    Period,
    Settings,
)
from super_duper_meme.polymarket.client import PolymarketClient
from super_duper_meme.polymarket.leaderboard import fetch_top_traders
from super_duper_meme.polymarket.markets import (
    fetch_markets_by_token_ids,
    fetch_midpoints,
)
from super_duper_meme.polymarket.portfolios import fetch_portfolios
from super_duper_meme.render.json_out import render_json
from super_duper_meme.render.markdown import render_markdown

app = typer.Typer(
    add_completion=False,
    help="Analyze top Polymarket traders and predict consensus trades.",
)
err_console = Console(stderr=True)


@app.command()
def main(
    top: int = typer.Option(20, "--top", help="Number of top traders to analyze."),
    period: Period = typer.Option("week", "--period", help="Leaderboard window."),
    metric: Metric = typer.Option("pnl", "--metric", help="Leaderboard ranking metric."),
    top_trades: int = typer.Option(10, "--top-trades", help="How many predicted trades to surface."),
    model: str = typer.Option(DEFAULT_MODEL, "--model", help="Claude model id."),
    output_dir: Path = typer.Option(DEFAULT_OUTPUT_DIR, "--output-dir", help="Where to write reports."),
    cache_dir: Path = typer.Option(DEFAULT_CACHE_DIR, "--cache-dir", help="Override cache location."),
    no_cache: bool = typer.Option(False, "--no-cache", help="Skip on-disk cache."),
    stdout: bool = typer.Option(False, "--stdout", help="Print Markdown to stdout instead of writing files."),
    json_only: bool = typer.Option(False, "--json-only", help="Skip Markdown output."),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show progress and Claude usage."),
) -> None:
    """Run the cohort analysis end-to-end."""
    settings = Settings(
        top=top,
        period=period,
        metric=metric,
        top_trades=top_trades,
        model=model,
        output_dir=output_dir,
        cache_dir=cache_dir,
        no_cache=no_cache,
        stdout=stdout,
        json_only=json_only,
        verbose=verbose,
    )
    try:
        asyncio.run(_run(settings))
    except KeyboardInterrupt:
        err_console.print("[yellow]Interrupted.[/yellow]")
        raise typer.Exit(code=130)
    except Exception as exc:  # surface clean error to the user
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=1) from exc


async def _run(settings: Settings) -> None:
    log = _make_logger(settings.verbose)
    now = datetime.now(timezone.utc)

    async with PolymarketClient(
        cache_dir=settings.cache_dir,
        no_cache=settings.no_cache,
    ) as client:
        log(f"[1/6] Fetching top {settings.top} traders by {settings.metric} over {settings.period}...")
        traders = await fetch_top_traders(
            client, period=settings.period, metric=settings.metric, n=settings.top
        )
        if not traders:
            raise RuntimeError("Leaderboard returned 0 traders.")
        log(f"      → got {len(traders)} traders")

        log(f"[2/6] Fetching positions + activity for {len(traders)} wallets...")
        portfolios = await fetch_portfolios(
            client,
            [t.proxy_wallet for t in traders],
            period_days=PERIOD_TO_DAYS[settings.period],
        )
        position_count = sum(len(p.positions) for p in portfolios)
        trade_count = sum(len(p.trades) for p in portfolios)
        log(f"      → {position_count} positions, {trade_count} recent trades")

        log("[3/6] Aggregating cohort signals...")
        token_ids = sorted({pos.asset for p in portfolios for pos in p.positions if pos.asset})
        log(f"      → {len(token_ids)} unique outcome tokens to enrich")

        log(f"[4/6] Fetching market metadata + midpoints for {len(token_ids)} tokens...")
        markets_by_token = await fetch_markets_by_token_ids(client, token_ids)
        midpoints = await fetch_midpoints(client, token_ids)
        log(
            f"      → {len(markets_by_token)} markets resolved, "
            f"{len(midpoints)} midpoint prices"
        )

        cohort = aggregate(
            traders=traders,
            portfolios=portfolios,
            markets_by_token=markets_by_token,
            midpoints=midpoints,
            period=settings.period,
            metric=settings.metric,
            now=now,
        )
        log(f"      → {len(cohort.consensus)} (market, outcome) entries in consensus table")

    trader_rows = _build_trader_rows(traders, portfolios)

    log(f"[5/6] Calling {settings.model}...")
    result = run_analyst(
        cohort=cohort,
        traders=trader_rows,
        markets_by_token=markets_by_token,
        midpoints=midpoints,
        top_trades_target=settings.top_trades,
        model=settings.model,
    )
    log(
        f"      → input={result.usage.input_tokens} "
        f"output={result.usage.output_tokens} "
        f"cache_read={result.usage.cache_read_input_tokens} "
        f"cache_creation={result.usage.cache_creation_input_tokens}"
    )

    metadata = RunMetadata(
        as_of_utc=cohort.as_of_utc,
        period=settings.period,
        metric=settings.metric,
        top=settings.top,
        top_trades=settings.top_trades,
        model=settings.model,
    )
    md_text = render_markdown(
        output=result.output,
        cohort=cohort,
        traders=trader_rows,
        metadata=metadata,
    )
    json_text = render_json(
        output=result.output,
        cohort=cohort,
        traders=trader_rows,
        metadata=metadata,
    )

    log("[6/6] Rendering report...")
    if settings.stdout:
        sys.stdout.write(md_text)
        return

    settings.output_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y-%m-%dT%H-%M-%SZ")
    json_path = settings.output_dir / f"report-{stamp}.json"
    json_path.write_text(json_text, encoding="utf-8")
    written: list[Path] = [json_path]
    if not settings.json_only:
        md_path = settings.output_dir / f"report-{stamp}.md"
        md_path.write_text(md_text, encoding="utf-8")
        written.append(md_path)

    for path in written:
        err_console.print(f"[green]Wrote[/green] {path}")


def _build_trader_rows(traders, portfolios) -> list[TraderRow]:
    by_wallet = {p.wallet.lower(): p for p in portfolios}
    rows: list[TraderRow] = []
    for t in traders:
        portfolio = by_wallet.get(t.proxy_wallet.lower())
        rows.append(
            TraderRow(
                rank=t.rank,
                wallet=t.proxy_wallet,
                user_name=t.user_name,
                volume=t.volume,
                pnl=t.pnl,
                portfolio_value=portfolio.total_value if portfolio else 0.0,
                position_count=len(portfolio.positions) if portfolio else 0,
            )
        )
    return rows


def _make_logger(verbose: bool):
    def log(msg: str) -> None:
        if verbose:
            err_console.print(msg)

    return log


if __name__ == "__main__":
    app()
