"""Daily retention (DD 2.7; task 3.4): old operational rows go, billing and audit stay."""

from datetime import timedelta

import pytest
from api_support import NOW, new_user
from sqlalchemy import text

from tradelens.worker.retention import run_retention

pytestmark = pytest.mark.integration


def count(conn, sql, **params):
    return conn.execute(text(sql), params).scalar()


def test_retention_purges_90d_deliveries_keeps_billing_and_audit(db):
    _, uid = new_user(db)
    old, recent = NOW - timedelta(days=91), NOW - timedelta(days=89)
    with db.begin() as conn:
        for at, ref in ((old, "old"), (recent, "new")):
            conn.execute(
                text(
                    "INSERT INTO alert_deliveries (user_id, instrument, timeframe, event_kind,"
                    " event_ref, channel, status, summary, created_at) VALUES (:u, 'EUR_USD', '1h',"
                    " 'setup_confirmed', :r, 'in_app', 'sent', 'x', :t)"
                ),
                {"u": uid, "r": ref, "t": at},
            )
        conn.execute(
            text(
                "INSERT INTO payments (user_id, amount_minor, currency, razorpay_payment_id, status,"
                " is_first_payment, paid_at) VALUES (:u, 99900, 'INR', 'pay_retention01', 'captured',"
                " true, :t)"
            ),
            {"u": uid, "t": NOW - timedelta(days=400)},
        )
        conn.execute(
            text(
                "INSERT INTO admin_audit_log (actor_id, action, target_type, target_id, at)"
                " VALUES (:u, 'plan.change', 'user', :tid, :t)"
            ),
            {"u": uid, "tid": uid, "t": NOW - timedelta(days=400)},
        )
        conn.execute(
            text(
                "INSERT INTO email_outbox (kind, to_email, subject, status, sent_at)"
                " VALUES ('verify', 'r@example.com', 's', 'sent', :t)"
            ),
            {"t": NOW - timedelta(days=31)},
        )
        conn.execute(
            text(
                "INSERT INTO email_outbox (kind, to_email, subject, status, failed_at)"
                " VALUES ('verify', 'r@example.com', 's', 'failed', :t)"
            ),
            {"t": NOW - timedelta(days=60)},
        )
        conn.execute(
            text(
                "INSERT INTO sessions (id, user_id, kind, expires_at) VALUES ('ret-old', :u, 'app', :t)"
            ),
            {"u": uid, "t": NOW - timedelta(days=8)},
        )
        conn.execute(
            text("INSERT INTO app_errors (service, message, at) VALUES ('api', 'x', :t)"),
            {"t": NOW - timedelta(days=31)},
        )
    with db.begin() as conn:
        counts = run_retention(conn, NOW)
    assert counts["alert_deliveries"] == 1 and counts["app_errors"] >= 1
    with db.begin() as conn:
        assert count(conn, "SELECT count(*) FROM alert_deliveries WHERE user_id = :u", u=uid) == 1
        assert count(conn, "SELECT count(*) FROM payments WHERE user_id = :u", u=uid) == 1
        assert count(conn, "SELECT count(*) FROM admin_audit_log WHERE actor_id = :u", u=uid) == 1
        assert (
            count(
                conn,
                "SELECT count(*) FROM email_outbox WHERE to_email = 'r@example.com'"
                " AND status = 'failed'",
            )
            == 1
        )  # failed mail kept until 90 days
        assert (
            count(
                conn,
                "SELECT count(*) FROM email_outbox WHERE to_email = 'r@example.com'"
                " AND status = 'sent'",
            )
            == 0
        )
        assert count(conn, "SELECT count(*) FROM sessions WHERE id = 'ret-old'") == 0
