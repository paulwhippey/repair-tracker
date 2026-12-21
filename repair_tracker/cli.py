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
    """Create a user account. The password is asked for, or piped in with --password-stdin."""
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
    """Check the stock figures against the stock movements and parts used."""
    problems = stock.check_consistency(get_db())
    if problems:
        for problem in problems:
            click.echo(problem)
        raise click.ClickException(f"{len(problems)} problem(s) found.")
    click.echo("Stock figures are consistent.")


@click.command("check-history")
@with_appcontext
def check_history_command() -> None:
    """Check each item's status history against its status and the allowed flow."""
    problems = history.check_consistency(get_db())
    if problems:
        for problem in problems:
            click.echo(problem)
        raise click.ClickException(f"{len(problems)} problem(s) found.")
    click.echo("Status histories are consistent.")


@click.command("reindex-search")
@with_appcontext
def reindex_search_command() -> None:
    """Rebuild the search tables from the real data, if search looks wrong."""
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
    """Show disk, memory, load, temperature, updates and backups for this host.
    With --check, exit 1 if anything is at warning or problem level.
    """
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
    """Delete an item and its log, photos, history and parts used. This cannot be undone.
    CODE is the R- code (R-0007) or the 12 digit Item ID. Back up first.
    """
    db = get_db()
    # Match usernames ignoring case, as sign in does.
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
    # Typing the Item ID back guards against deleting the wrong item.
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
    # Remove files that no other photo record uses.
    for sha256, extension in orphans:
        upload_dir = current_app.config["UPLOAD_DIR"]
        # The thumbnail goes too but is not counted.
        images.thumb_path(upload_dir, sha256).unlink(missing_ok=True)
        try:
            images.path_for(upload_dir, sha256, extension).unlink()
            removed += 1
        except FileNotFoundError:
            pass
    click.echo(f"Deleted {code_text}. {removed} photo file(s) removed from disk.")
    click.echo("Note: if this was the newest item, the next item added will reuse its R- code.")
    click.echo("Run check-stock and check-history to confirm everything still adds up.")


def init_app(app: Flask) -> None:
    """Add the command line tools to the app's `flask` command."""
    app.cli.add_command(create_user_command)
    app.cli.add_command(check_stock_command)
    app.cli.add_command(check_history_command)
    app.cli.add_command(reindex_search_command)
    app.cli.add_command(delete_item_command)
    app.cli.add_command(host_status_command)
