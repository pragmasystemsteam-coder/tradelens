"""Alert rules on a downgrade: suspended, never deleted (DD 4.3; review focus 3)."""

from tradelens.core.limits import Limits, with_defaults
from tradelens.modules.alerts.public import suspension_reasons

FREE = Limits(with_defaults({"asset_classes": ["forex"], "max_alert_rules": 2}))
PRO = Limits(
    with_defaults(
        {
            "asset_classes": ["forex", "metal", "energy"],
            "max_alert_rules": 20,
            "custom_settings": True,
            "max_profiles": 3,
        }
    )
)


def rule(classes=("forex",), paused=False, profile=None):
    return {"asset_classes": list(classes), "paused": paused, "profile_version_id": profile}


def test_free_suspends_commodity_custom_and_over_limit_oldest_stay():
    rules = [rule(), rule(("metal",)), rule(profile="pv1"), rule(paused=True), rule(), rule()]
    assert suspension_reasons(rules, FREE) == [
        None,
        "plan_assets",
        "plan_custom",
        None,
        None,
        "plan_limit",
    ]


def test_pro_restores_everything():
    rules = [rule(), rule(("metal",)), rule(profile="pv1"), rule(), rule()]
    assert suspension_reasons(rules, PRO) == [None] * 5
