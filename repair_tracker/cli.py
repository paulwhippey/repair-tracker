"""Command line tools. Run with: flask --app repair_tracker <command>"""

import sys

import click
from flask import Flask
from flask.cli import with_appcontext

from . import history, search, stock, users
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


def init_app(app: Flask) -> None:
    app.cli.add_command(create_user_command)
    app.cli.add_command(check_stock_command)
    app.cli.add_command(check_history_command)
    app.cli.add_command(reindex_search_command)
