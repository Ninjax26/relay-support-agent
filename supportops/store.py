"""Run persistence for SQLite (local) and PostgreSQL (hosted).

`Store` composes focused mixins from supportops.storage: history, policies,
the durable job queue, and review decisions with their delivery outbox.
"""
from .storage.base import StoreBase, DEFAULT_DB, QueueFull, LeaseLost, CancelRequested
from .storage.history import HistoryMixin
from .storage.policies import PoliciesMixin
from .storage.queue import QueueMixin
from .storage.retention import RetentionMixin
from .storage.reviews import ReviewsMixin

__all__ = ["Store", "DEFAULT_DB", "QueueFull", "LeaseLost", "CancelRequested"]


class Store(HistoryMixin, PoliciesMixin, QueueMixin, ReviewsMixin, RetentionMixin, StoreBase):
    pass
