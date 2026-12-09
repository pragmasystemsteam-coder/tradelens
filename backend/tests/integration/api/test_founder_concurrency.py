"""Review focus 4: 150 concurrent founder claims with a cap of 100 (real PostgreSQL)."""

import threading
import uuid

import pytest
from api_support import NOW
from plans_util import plan_code
from sqlalchemy import create_engine, text

from tradelens.modules.billing.public import claim_founder_slot

pytestmark = pytest.mark.integration
CLAIMS, CAP = 150, 100
POOL = 60  # PostgreSQL allows 100 connections by default; 60 claims run at the same moment


def test_150_concurrent_founder_claims_cap_100(db):
    code = plan_code("pro_annual_founder")
    with db.begin() as conn:
        conn.execute(
            text("UPDATE founder_slots SET used = 0, cap = :c WHERE plan_code = :p"),
            {"c": CAP, "p": code},
        )
        users = [
            str(
                conn.execute(
                    text(
                        "INSERT INTO users (email, password_hash, email_verified_at) VALUES (:e, 'x', now())"
                        " RETURNING id"
                    ),
                    {"e": f"f{uuid.uuid4().hex[:10]}@example.com"},
                ).scalar()
            )
            for _ in range(CLAIMS)
        ]
    engine = create_engine(db.url, pool_size=POOL, max_overflow=0, pool_timeout=60)
    start = threading.Event()
    results: list[object] = []
    lock = threading.Lock()

    def claim(uid):
        start.wait()
        try:
            with engine.connect() as conn, conn.begin():
                got = claim_founder_slot(conn, code, uid, None, NOW, 30)
        except Exception as exc:  # noqa: BLE001 - reported by the assertion below
            got = exc
        with lock:
            results.append(got)

    threads = [threading.Thread(target=claim, args=(u,)) for u in users]
    for t in threads:
        t.start()
    start.set()
    for t in threads:
        t.join(timeout=60)
    engine.dispose()
    assert not [r for r in results if isinstance(r, Exception)]
    made = [r for r in results if r is not None]
    assert len(results) == CLAIMS
    assert len(made) == CAP  # exactly 100 reservations; the other 50 answer offer_full
    with db.begin() as conn:
        used = conn.execute(
            text("SELECT used FROM founder_slots WHERE plan_code = :p"), {"p": code}
        ).scalar()
        rows = conn.execute(
            text(
                "SELECT count(*) FROM founder_claims WHERE plan_code = :p AND status = 'reserved'"
            ),
            {"p": code},
        ).scalar()
    assert used == rows == CAP
