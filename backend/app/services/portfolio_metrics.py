"""Read-only per-profile operational signals. A schedule is not a receipt."""
from sqlalchemy import func, select

from app.models import DeliveryEvent, Destination, ExportPlan, ContentRightsEvidenceRecord


def export_progress(db, workspace, now):
    from app.services.plan_decisions import closed_plans
    verified = select(DeliveryEvent.id).where(
        DeliveryEvent.plan_id == ExportPlan.id, DeliveryEvent.state == "verified"
    ).exists()
    outstanding = select(ExportPlan.planned_at).join(Destination).where(
        Destination.workspace_id == workspace, ExportPlan.status == "planned", ~verified, ExportPlan.id.not_in(closed_plans())
    ).subquery()
    date = outstanding.c.planned_at
    total, due, upcoming = db.execute(select(
        func.count(), func.count().filter(date <= now), func.min(date).filter(date > now)
    ).select_from(outstanding)).one()
    last = db.scalar(select(func.max(DeliveryEvent.recorded_at)).select_from(DeliveryEvent)
                     .join(ExportPlan).join(Destination).where(
                         Destination.workspace_id == workspace, DeliveryEvent.state == "verified"))
    return dict(planned_exports_count=total, overdue_exports=due, next_export_at=upcoming,
                last_verified_at=last)


def legacy_permission_ids(db, workspace):
    evidence = ContentRightsEvidenceRecord
    ranked = select(
        evidence.video_id, evidence.evidence_reference, evidence.revoked,
        func.row_number().over(partition_by=evidence.video_id,
                               order_by=(evidence.created_at.desc(), evidence.id.desc())).label("position"),
    ).where(evidence.workspace_id == workspace).subquery()
    return db.scalars(select(ranked.c.video_id).where(
        ranked.c.position == 1, ranked.c.revoked.is_(False),
        ranked.c.evidence_reference == "Operator confirmed rights on import")).all()


def permission_gaps(db, workspace):
    from app.models import Video
    from app.services.content_rights_verification_service import verify_content_rights
    ids = db.scalars(select(Video.id).where(Video.workspace_id == workspace))
    return [video for video in ids if not verify_content_rights(
        db, workspace_id=workspace, video_id=video).confirmed]
