"""The entry point gunicorn uses: `gunicorn wsgi:app`.

REPAIR_TRACKER_INSTANCE says where the database, uploads and secret key live. On the host it
is /var/lib/repair-tracker. Without it the app uses an `instance` folder next to the code.
"""

from repair_tracker import create_app

app = create_app()
