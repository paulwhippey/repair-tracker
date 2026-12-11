"""Pages that are not part of a specific feature."""

from flask import Blueprint, render_template

from . import items, profit, status, stock
from .auth import login_required
from .db import get_db

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def index():
    db = get_db()
    return render_template(
        "index.html",
        counts=items.count_by_status(db),
        statuses=status.STATUSES,
        totals=profit.totals(db),
        low_stock=stock.low_stock_count(db),
    )
