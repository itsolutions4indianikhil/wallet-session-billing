import time

from django.db.utils import OperationalError


def run_with_lock_retry(fn, *args, max_attempts=3, **kwargs):
    """Retry a callable on transient 'database is locked' errors.

    SQLite can raise this when concurrent writers upgrade from a shared
    lock; on PostgreSQL row locks make it unnecessary but harmless.
    """
    for attempt in range(max_attempts):
        try:
            return fn(*args, **kwargs)
        except OperationalError as exc:
            if 'locked' not in str(exc).lower() or attempt == max_attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))
