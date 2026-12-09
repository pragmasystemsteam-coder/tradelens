"""Daily retention job (DD 2.7; task 3.4).

Alert deliveries after 90 days; expired sessions and e-mail tokens after 7 days; sent
e-mails after 30 days, failed ones after 90; application errors after 30 days. Candles,
events, zones, setups, billing rows and the audit log are never purged.
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import Connection

from tradelens.modules.accounts.public import purge_expired_sessions
from tradelens.modules.alerts.public import purge_old_deliveries
from tradelens.modules.monitoring.public import purge_old_errors
from tradelens.modules.notifications.public import purge_old_emails

logger = logging.getLogger(__name__)


def run_retention(conn: Connection, now: datetime) -> dict[str, int]:
    """Delete what the retention rules allow; returns rows deleted per kind."""
    counts = {
        "alert_deliveries": purge_old_deliveries(conn, now),
        "sessions_and_tokens": purge_expired_sessions(conn, now),
        "emails": purge_old_emails(conn, now),
        "app_errors": purge_old_errors(conn, now),
    }
    logger.info("retention pass", extra=counts)
    return counts
