"""Every router the API serves, in one list."""

from fastapi import APIRouter

from tradelens.modules.accounts.router import dev_router as dev_accounts_router
from tradelens.modules.accounts.router import router as accounts_router
from tradelens.modules.admin.router import router as admin_router
from tradelens.modules.alerts.router import dev_router as dev_alerts_router
from tradelens.modules.alerts.router import router as alerts_router
from tradelens.modules.analysis.router import router as dev_chart_router
from tradelens.modules.billing.router import router as billing_router
from tradelens.modules.charts.router import router as charts_router
from tradelens.modules.customization.router import router as customization_router
from tradelens.modules.market_data.router import router as market_router
from tradelens.modules.monitoring.router import router as monitoring_router
from tradelens.modules.notifications.router import router as notifications_router
from tradelens.modules.realtime.router import router as realtime_router
from tradelens.modules.scanner.router import router as scanner_router
from tradelens.modules.watchlists.router import router as watchlists_router

ROUTERS: tuple[APIRouter, ...] = (
    monitoring_router,
    accounts_router,
    market_router,
    scanner_router,
    charts_router,
    watchlists_router,
    customization_router,
    alerts_router,
    notifications_router,
    realtime_router,
    billing_router,
    admin_router,
)
# Mounted only when APP_ENV=development (task 1.10 dev chart; task 3.2 dev verification link;
# task 3.7 fake close and outbox view;
# never in staging or production).
DEV_ROUTERS: tuple[APIRouter, ...] = (dev_chart_router, dev_accounts_router, dev_alerts_router)
