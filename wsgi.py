"""Entry point for gunicorn: `gunicorn wsgi:app`.
REPAIR_TRACKER_INSTANCE sets where data lives (/var/lib/repair-tracker on the host).
"""

from repair_tracker import create_app

app = create_app()
