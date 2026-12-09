"""Public interface of monitoring for the roots (ADR-0001 section 4)."""

from tradelens.modules.monitoring.service import purge_old_errors

__all__ = ["purge_old_errors"]
