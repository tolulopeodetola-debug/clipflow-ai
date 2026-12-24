import unittest

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import (
    create_engine,
    event,
    insert,
    delete,
    MetaData,
    Table,
    Column,
    String,
)

from sqlalchemy.exc import IntegrityError

from app.models import PublishingHandoff


class TestPublishingHandoffModel(unittest.TestCase):

    def setUp(self):

        self.engine = create_engine(
            "sqlite:///:memory:"
        )

        self.addCleanup(self.engine.dispose)

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, record):

            connection.execute(
                "PRAGMA foreign_keys=ON"
            )

        self.metadata = MetaData()

        self.parent_fields = {
            "workspace_id": "workspaces",
            "clip_asset_id": "clip_assets",
            "clip_autopilot_id": "clip_autopilots",
            "policy_id": "autopilot_policies",
            "score_id": "clip_scores",
            "review_decision_id": "review_decisions",
            "approval_event_id": "autopilot_events",
        }

        self.parents = {}

        for field, name in self.parent_fields.items():

            self.parents[field] = Table(
                name,
                self.metadata,
                Column(
                    "id",
                    String(36),
                    primary_key=True,
                ),
            )

        self.table = (
            PublishingHandoff.__table__
            .to_metadata(self.metadata)
        )

        self.metadata.create_all(self.engine)

        self.now = datetime.now(timezone.utc)

        self.payload = {
            "id": str(uuid4()),
            "approval_origin": "human",
            "approved_at": self.now,
            "lifecycle_version": 4,
            "policy_snapshot": {
                "schema_version": "1.0",
            },
            "readiness_snapshot": {
                "publishing_authorized": False,
            },
            "created_at": self.now,
        }

        with self.engine.begin() as connection:

            for field, table in self.parents.items():

                identity = str(uuid4())

                self.payload[field] = identity

                connection.execute(
                    insert(table).values(id=identity)
                )

    def save(self, payload=None):

        if payload is None:
            payload = self.payload

        with self.engine.begin() as connection:

            connection.execute(
                insert(self.table).values(**payload)
            )

    def assert_invalid(self, **changes):

        payload = {
            **self.payload,
            **changes,
        }

        with self.assertRaises(IntegrityError):

            self.save(payload)

    def assert_duplicate(self, field):

        self.save()

        payload = {
            **self.payload,
            "id": str(uuid4()),
        }

        unique_fields = (
            "clip_asset_id",
            "clip_autopilot_id",
            "review_decision_id",
            "approval_event_id",
        )

        with self.engine.begin() as connection:

            for name in unique_fields:

                if name == field:
                    continue

                identity = str(uuid4())

                connection.execute(
                    insert(
                        self.parents[name]
                    ).values(id=identity)
                )

                payload[name] = identity

        with self.assertRaises(IntegrityError):

            self.save(payload)

    def test_01_valid_human_handoff(self):

        self.save()

        with self.engine.connect() as connection:

            row = connection.execute(
                self.table.select()
            ).mappings().one()

            self.assertEqual(
                row["approval_origin"],
                "human",
            )

            self.assertEqual(
                row["id"],
                self.payload["id"],
            )

    def test_02_valid_automatic_handoff(self):

        self.save({
            **self.payload,
            "approval_origin": "automation",
        })

    def test_03_duplicate_clip(self):

        self.assert_duplicate("clip_asset_id")

    def test_04_duplicate_lifecycle(self):

        self.assert_duplicate("clip_autopilot_id")

    def test_05_duplicate_review(self):

        self.assert_duplicate("review_decision_id")

    def test_06_duplicate_approval_event(self):

        self.assert_duplicate("approval_event_id")

    def test_07_invalid_approval_origin(self):

        self.assert_invalid(
            approval_origin="system"
        )

    def test_08_invalid_lifecycle_version(self):

        self.assert_invalid(
            lifecycle_version=1
        )

    def test_09_invalid_timestamp_order(self):

        self.assert_invalid(
            created_at=self.now - timedelta(seconds=1)
        )

    def test_10_missing_workspace(self):

        self.assert_invalid(
            workspace_id=str(uuid4())
        )

    def test_11_missing_clip(self):

        self.assert_invalid(
            clip_asset_id=str(uuid4())
        )

    def test_12_missing_lifecycle(self):

        self.assert_invalid(
            clip_autopilot_id=str(uuid4())
        )

    def test_13_missing_policy(self):

        self.assert_invalid(
            policy_id=str(uuid4())
        )

    def test_14_missing_score(self):

        self.assert_invalid(
            score_id=str(uuid4())
        )

    def test_15_missing_review(self):

        self.assert_invalid(
            review_decision_id=str(uuid4())
        )

    def test_16_missing_approval_event(self):

        self.assert_invalid(
            approval_event_id=str(uuid4())
        )

    def test_17_null_policy_snapshot(self):

        self.assert_invalid(
            policy_snapshot=None
        )

    def test_18_null_readiness_snapshot(self):

        self.assert_invalid(
            readiness_snapshot=None
        )

    def test_19_required_fields(self):

        for field in self.payload:

            with self.subTest(field=field):

                self.assert_invalid(
                    **{field: None}
                )

    def test_20_protected_parent_records(self):

        self.save()

        for field, table in self.parents.items():

            with self.subTest(field=field):

                with self.assertRaises(IntegrityError):

                    with self.engine.begin() as connection:

                        connection.execute(
                            delete(table).where(
                                table.c.id
                                == self.payload[field]
                            )
                        )

    def test_21_foreign_keys_enabled(self):

        with self.engine.connect() as connection:

            self.assertEqual(
                connection.exec_driver_sql(
                    "PRAGMA foreign_keys"
                ).scalar(),
                1,
            )

    def test_22_no_external_publishing_state(self):

        self.assertNotIn(
            "published_at",
            self.table.columns,
        )

        self.assertNotIn(
            "platform_post_id",
            self.table.columns,
        )

        self.assertNotIn(
            "publishing_authorized",
            self.table.columns,
        )


if __name__ == "__main__":

    unittest.main()
