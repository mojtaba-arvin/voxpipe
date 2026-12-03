"""The supervised ingestion worker must service durable tenant erasures."""

from __future__ import annotations

import unittest
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from voxpipe.ingestion.recovery import ReconciliationReport
from voxpipe.ingestion.worker import run_forever


class IdleWorker:
    def __init__(self) -> None:
        self.worker_id = str(uuid4())

    def register_worker(self, tenant_id: str) -> None:
        pass

    def heartbeat_worker(self, tenant_id: str) -> None:
        pass

    def stop_worker(self, tenant_id: str) -> None:
        pass

    def run_once(self, tenant_id: str) -> SimpleNamespace:
        return SimpleNamespace(job_id=None, outcome="idle", error_code=None)


class StopAfterTenantsReconciled:
    def __init__(self, stop_event: Event, expected: int) -> None:
        self.stop_event = stop_event
        self.expected = expected
        self.calls: list[tuple[str, int]] = []

    def run(self, *, tenant_id: str, limit: int) -> ReconciliationReport:
        self.calls.append((tenant_id, limit))
        if len(self.calls) == self.expected:
            self.stop_event.set()
        return ReconciliationReport(items=(), erasure_completed=1)


class WorkerReconciliationTests(unittest.TestCase):
    def test_supervisor_runs_reconciliation_for_each_allowlisted_tenant(self) -> None:
        tenants = [str(uuid4()), str(uuid4())]
        stop_event = Event()
        reconciler = StopAfterTenantsReconciled(stop_event, expected=len(tenants))

        run_forever(
            IdleWorker(),
            tenants,
            stop_event,
            poll_seconds=0.01,
            heartbeat_interval_seconds=0.01,
            reconciler=reconciler,
            reconciliation_interval_seconds=0.01,
        )

        self.assertEqual(reconciler.calls, [(tenant, 100) for tenant in tenants])

    def test_supervisor_rejects_non_positive_reconciliation_interval(self) -> None:
        with self.assertRaises(ValueError):
            run_forever(
                IdleWorker(),
                [str(uuid4())],
                Event(),
                reconciler=StopAfterTenantsReconciled(Event(), expected=1),
                reconciliation_interval_seconds=0,
            )


if __name__ == "__main__":
    unittest.main()
