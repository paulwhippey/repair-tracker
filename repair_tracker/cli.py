"""Command line tools. Run with: flask --app repair_tracker <command>"""

import sys

import click
from flask import Flask, current_app
from flask.cli import with_appcontext

from . import deletion, history, hoststatus, images, items, search, stock, users
from .db import get_db


@click.command("create-user")
@click.argument("username")
@click.option(
    "--password-stdin",
    is_flag=True,
    help="Read the password from standard input instead of asking for it.",
)
@with_appcontext
def create_user_command(username: str, password_stdin: bool) -> None:
    """Create a user account.

    The password is never given on the command line, where it would show in the process list
    and the shell history. It is asked for, or piped in with --password-stdin.
    """
    if password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
    try:
        users.create_user(get_db(), username, password)
    except ValueError as error:
        raise click.ClickException(str(error)) from None
    click.echo(f"Created user {username}.")


@click.command("check-stock")
@with_appcontext
def check_stock_command() -> None:
    """Check that the stock figures agree with the stock movements and the parts used."""
    problems = stock.check_consistency(get_db())
    if problems:
        for problem in problems:
            click.echo(problem)
        raise click.ClickException(f"{len(problems)} problem(s) found.")
    click.echo("Stock figures are consistent.")


@click.command("check-history")
@with_appcontext
def check_history_command() -> None:
    """Check that every item's status history agrees with its status and with the flow."""
    problems = history.check_consistency(get_db())
    if problems:
        for problem in problems:
            click.echo(problem)
        raise click.ClickException(f"{len(problems)} problem(s) found.")
    click.echo("Status histories are consistent.")


@click.command("reindex-search")
@with_appcontext
def reindex_search_command() -> None:
    """Rebuild the search tables from the real data. Use it if search ever seems out of step."""
    search.rebuild_index(get_db())
    click.echo("Search index rebuilt.")


@click.command("host-status")
@click.option(
    "--check",
    is_flag=True,
    help="Exit with an error if anything is at warning or problem level, for scripts.",
)
@with_appcontext
def host_status_command(check: bool) -> None:
    """Show disk, memory, load, temperature, updates and backups for this host."""
    report = hoststatus.collect(hoststatus.Sources.from_config(current_app.config))
    for section in report.sections:
        if not section.lines:
            continue
        click.echo(section.title.upper())
        for line in section.lines:
            marker = f"  [{line.word}]" if line.word and line.level != hoststatus.OK else ""
            click.echo(f"  {line.label + ':':<42} {line.value}{marker}")
            if line.detail and line.level in (hoststatus.WARN, hoststatus.ERROR):
                click.echo(f"      {line.detail}")
        click.echo("")
    problems = report.problems()
    if problems:
        click.echo(f"{len(problems)} thing(s) need attention.")
        if check:
            raise click.exceptions.Exit(1)
    else:
        click.echo("Nothing needs attention.")


@click.command("delete-item")
@click.argument("code")
@click.option("--user", "username", required=True, help="Who is deleting it, for the activity log.")
@click.option("--yes", is_flag=True, help="Do not ask for confirmation.")
@click.option("--dry-run", is_flag=True, help="Show what would be deleted and stop.")
@click.option(
    "--keep-stock",
    is_flag=True,
    help="Do not put the item's parts back into stock, because they really were used up.",
)
@with_appcontext
def delete_item_command(
    code: str, username: str, yes: bool, dry_run: bool, keep_stock: bool
) -> None:
    """Delete an item and its repair log, photos, status history and parts used.

    CODE is the item's R- code (R-0007) or its 12 digit Item ID. The web app cannot delete
    items. This is for items made by mistake. Make a backup first: this cannot be undone.
    """
    db = get_db()
    user = db.execute(
        "SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,)
    ).fetchone()
    if user is None:
        raise click.ClickException(f"There is no user called '{username}'.")
    try:
        item = deletion.find_item(db, code)
    except ValueError as error:
        raise click.ClickException(str(error)) from None
    counts = deletion.summary(db, item)
    code_text = items.item_code(item["id"])
    click.echo(f"{code_text}  Item ID {item['item_ref']}  {item['make']} {item['model']}")
    click.echo(f"Status: {item['status']}   Acquired: {item['acquired_on']}")
    click.echo("This will delete:")
    click.echo(f"  {counts['log_entries']} repair log entries")
    click.echo(f"  {counts['status_changes']} status history rows")
    click.echo(f"  {counts['photos']} photo records")
    click.echo(f"  {counts['document_links']} document links")
    click.echo(f"  {counts['part_lines']} parts used lines ({counts['parts']} parts)")
    if counts["part_lines"]:
        click.echo(
            "The parts stay as used and stock is not changed."
            if keep_stock
            else "The parts will be put back into stock."
        )
    if item["status"] == "sold":
        click.echo("WARNING: this item was sold. Deleting it removes the sale from the profit.")
    if dry_run:
        click.echo("Dry run: nothing was deleted.")
        return
    if not yes:
        click.echo("This cannot be undone. Make a backup first if you are not sure.")
        answer = click.prompt(f"Type the Item ID {item['item_ref']} to delete it", default="")
        if answer.strip() != item["item_ref"]:
            raise click.ClickException("That does not match. Nothing was deleted.")
    try:
        orphans = deletion.delete_item(db, user["id"], item["id"], keep_stock=keep_stock)
    except ValueError as error:
        raise click.ClickException(str(error)) from None
    removed = 0
    for sha, ext in orphans:
        upload_dir = current_app.config["UPLOAD_DIR"]
        # The thumbnail goes too, and does not count as a photo file.
        images.thumb_path(upload_dir, sha).unlink(missing_ok=True)
        try:
            images.path_for(upload_dir, sha, ext).unlink()
            removed += 1
        except FileNotFoundError:
            pass
    click.echo(f"Deleted {code_text}. {removed} photo file(s) removed from disk.")
    click.echo("Note: if this was the newest item, the next item added will reuse its R- code.")
    click.echo("Run check-stock and check-history to confirm everything still adds up.")


def init_app(app: Flask) -> None:
    app.cli.add_command(create_user_command)
    app.cli.add_command(check_stock_command)
    app.cli.add_command(check_history_command)
    app.cli.add_command(reindex_search_command)
    app.cli.add_command(delete_item_command)
    app.cli.add_command(host_status_command)
