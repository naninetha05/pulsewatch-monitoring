"""Wait for the web migration on independently scheduled Render services."""

import time

from sqlalchemy.exc import OperationalError

from app.database import require_schema
from app.worker import main

if __name__ == "__main__":
    for _ in range(60):
        try:
            require_schema()
            break
        except (OperationalError, RuntimeError):
            time.sleep(5)
    else:
        raise SystemExit("Migration not ready after five minutes")
    main()
