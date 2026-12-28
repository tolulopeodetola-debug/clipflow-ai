"""Internal adapter protocol. No provider implementation is registered."""
from dataclasses import dataclass
from typing import Literal, Protocol

from app.models import Destination, ExportPlan
from app.services.delivery_journal import DeliveryBlocked, claim, latest, record


@dataclass(frozen=True)
class Receipt:
    request_id: str
    destination_id: str
    outcome: Literal["accepted", "unknown", "denied", "expired", "throttled", "verified", "rejected"]
    remote_id: str | None = None
    wait_seconds: int = 0


class Adapter(Protocol):
    def submit(self, request_id: str, destination_id: str, handoff_id: str) -> Receipt: ...
    def lookup(self, request_id: str, destination_id: str, remote_id: str | None) -> Receipt: ...


def apply_receipt(factory, workspace, plan_id, destination, event_id, receipt):
    if (not isinstance(receipt, Receipt) or receipt.request_id != plan_id
            or receipt.destination_id != destination):
        raise DeliveryBlocked("Receipt does not match the request and destination.")
    return record(factory, workspace, plan_id, event_id, receipt.outcome,
                  remote_id=receipt.remote_id, wait_seconds=receipt.wait_seconds)


def submit(factory, workspace, plan_id, adapter: Adapter, authorize):
    target = {}

    def check(db, plan):
        target.update(destination=plan.destination_id, handoff=plan.handoff_id)
        return authorize(db, plan)

    event = claim(factory, workspace, plan_id, check,
                  prepared_digest=getattr(getattr(adapter, "upload", None), "digest", None))
    try:
        receipt = adapter.submit(plan_id, target["destination"], target["handoff"])
    except (OSError, TimeoutError):
        return record(factory, workspace, plan_id, event["event_id"], "unknown")
    return apply_receipt(factory, workspace, plan_id, target["destination"], event["event_id"], receipt)


def reconcile(factory, workspace, plan_id, adapter: Adapter):
    """Look up a prior attempt. Never call submit or infer failure from a missing receipt."""
    with factory() as db:
        plan = db.get(ExportPlan, plan_id)
        if not plan or db.get(Destination, plan.destination_id).workspace_id != workspace:
            raise DeliveryBlocked("Plan unavailable.")
        previous = latest(db, plan_id)
        if not previous or previous.state not in {"submitting", "unknown", "accepted"}:
            raise DeliveryBlocked("No pending receipt.")
        destination, event_id, remote_id = plan.destination_id, previous.id, previous.remote_id
    receipt = adapter.lookup(plan_id, destination, remote_id)
    if not isinstance(receipt, Receipt) or receipt.outcome not in {"accepted", "verified", "rejected"}:
        raise DeliveryBlocked("No authoritative receipt. Do not resubmit.")
    return apply_receipt(factory, workspace, plan_id, destination, event_id, receipt)
