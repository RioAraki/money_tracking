"""CLI entry point for money_tracking."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import click

from .config import get_config, _find_config_path
from .database import get_connection, get_db_path, init_db


@click.group()
@click.option("--config", "config_path", default=None, help="Path to config.yaml")
@click.pass_context
def cli(ctx, config_path):
    """Money Tracking - Personal finance tracker."""
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config_path


@cli.command("import")
@click.argument("file_path", type=click.Path(exists=True))
@click.option("--no-archive", is_flag=True, help="Don't archive file after import")
@click.pass_context
def import_file_cmd(ctx, file_path, no_archive):
    """Import a single CSV/PDF file."""
    from .pipeline.importer import import_file

    batch = import_file(file_path, ctx.obj["config_path"], archive=not no_archive)
    if batch.duplicate_count == -1:
        click.echo("File was already imported (identical hash).")
    else:
        click.echo(f"Done: {batch.new_count} new, {batch.duplicate_count} duplicates, "
                    f"{batch.error_count} errors")


@cli.command("import-all")
@click.option("--dir", "dir_path", default=None, help="Directory to scan (default: data/raw)")
@click.pass_context
def import_all_cmd(ctx, dir_path):
    """Import all CSV/PDF files from the raw data directory."""
    from .pipeline.importer import import_directory

    batches = import_directory(dir_path, ctx.obj["config_path"])
    total_new = sum(b.new_count for b in batches)
    total_dup = sum(b.duplicate_count for b in batches if b.duplicate_count >= 0)
    click.echo(f"\nTotal: {total_new} new transactions from {len(batches)} files, "
               f"{total_dup} duplicates")


@cli.command("reconcile")
@click.pass_context
def reconcile_cmd(ctx):
    """Run reconciliation on bank statements to find orphans."""
    from .pipeline.reconciler import reconcile

    conn = get_connection(get_db_path(ctx.obj["config_path"]))
    init_db(conn)
    reconcile(conn)
    conn.close()
    click.echo("Reconciliation complete.")


@cli.command("stats")
@click.option("--month", default=None, help="Month filter YYYY-MM")
@click.pass_context
def stats_cmd(ctx, month):
    """Show quick summary statistics."""
    from .database import get_summary_stats

    conn = get_connection(get_db_path(ctx.obj["config_path"]))
    start = f"{month}-01" if month else None
    end = f"{month}-31" if month else None
    stats = get_summary_stats(conn, start, end)
    conn.close()

    click.echo(f"Income:  CNY {stats['total_income']:,.2f}")
    click.echo(f"Expense: CNY {stats['total_expense']:,.2f}")
    click.echo(f"Net:     CNY {stats['net']:,.2f}")
    click.echo(f"Savings: {stats['savings_rate']:.1%}")
    click.echo(f"Transactions: {stats['tx_count']}")


@cli.command("retag")
@click.pass_context
def retag_cmd(ctx):
    """Backfill tags for all existing transactions based on tag rules."""
    from .config import get_config
    from .pipeline.categorizer import auto_tag
    from .models import Transaction, Direction, TxStatus

    cfg = get_config(ctx.obj["config_path"])
    conn = get_connection(get_db_path(ctx.obj["config_path"]))
    init_db(conn)

    rows = conn.execute(
        "SELECT id, description, counterparty, source, tags FROM transactions"
    ).fetchall()

    updated = 0
    for row in rows:
        text = " ".join(filter(None, [row["description"], row["counterparty"], row["source"]]))
        if not text:
            continue

        # Build a minimal Transaction for auto_tag
        tx = Transaction(
            source=row["source"] or "unknown",
            source_tx_id=str(row["id"]),
            tx_time="2000-01-01",
            amount=0,
            direction=Direction.EXPENSE,
            description=row["description"],
            counterparty=row["counterparty"],
            tags=row["tags"],
        )
        auto_tag([tx], cfg)
        if tx.tags != row["tags"]:
            conn.execute(
                "UPDATE transactions SET tags=? WHERE id=?",
                (tx.tags, row["id"]),
            )
            updated += 1

    conn.commit()
    conn.close()
    click.echo(f"Updated tags for {updated} transactions.")


@cli.command("init-db")
@click.pass_context
def init_db_cmd(ctx):
    """Initialize the database schema."""
    conn = get_connection(get_db_path(ctx.obj["config_path"]))
    init_db(conn)
    conn.close()
    click.echo("Database initialized.")


def main():
    cli()


if __name__ == "__main__":
    main()
