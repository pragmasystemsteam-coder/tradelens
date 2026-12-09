"""In-app notification links are same-site relative paths only (task 3.7; Day 8 security review)."""

from __future__ import annotations

from typing import Any

import pytest

from tradelens.modules.notifications.service import notify


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example",
        "//evil.example",
        "/\\evil.example",
        "/x\\y",
        "javascript:alert(1)",
        "/chart\n/x",
    ],
)
def test_notify_refuses_links_a_browser_reads_as_another_site(link: str) -> None:
    conn: Any = None  # the check runs before any database call
    with pytest.raises(ValueError, match="relative"):
        notify(conn, "u", "Title", "Body", link)
