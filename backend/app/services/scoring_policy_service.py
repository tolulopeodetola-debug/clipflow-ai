from uuid import UUID

from sqlalchemy import select, func, text
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from app.models import (
    Workspace,
    ScoringPolicy,
)

from app.services.scoring_config import (
    ScoringConfiguration,
    ScoringConfigurationError,
    validate_scoring_configuration,
    get_default_scoring_configuration,
)


class ScoringPolicyError(ValueError):
    """Base scoring policy service error."""


class ScoringPolicyNotFoundError(ScoringPolicyError):
    """Requested scoring policy does not exist."""


class ScoringWorkspaceNotFoundError(ScoringPolicyError):
    """Requested workspace does not exist."""


class ScoringPolicyIntegrityError(ScoringPolicyError):
    """Stored scoring policy configuration is invalid."""


def normalize_identifier(value, field_name):

    if not isinstance(value, (str, UUID)):
        raise ScoringPolicyError(
            f"Invalid {field_name}."
        )

    try:

        return str(UUID(str(value)))

    except (ValueError, TypeError, AttributeError):

        raise ScoringPolicyError(
            f"Invalid {field_name}."
        ) from None


def require_workspace(
    db: Session,
    workspace_id: str,
) -> Workspace:

    workspace_id = normalize_identifier(
        workspace_id,
        "workspace_id",
    )

    workspace = db.get(
        Workspace,
        workspace_id,
    )

    if workspace is None:

        raise ScoringWorkspaceNotFoundError(
            "Workspace not found."
        )

    return workspace


def get_policy_configuration(
    policy: ScoringPolicy,
) -> ScoringConfiguration:

    try:

        return validate_scoring_configuration(
            weights=policy.weights,
            thresholds=policy.thresholds,
            minimum_overall_score=(
                policy.minimum_overall_score
            ),
            minimum_confidence=(
                policy.minimum_confidence
            ),
        )

    except ScoringConfigurationError as exc:

        raise ScoringPolicyIntegrityError(
            f"Invalid stored scoring policy: "
            f"{policy.id}. {exc}"
        ) from exc


def serialize_timestamp(value):

    if value is None:

        return None

    return value.isoformat()


def serialize_policy(
    policy: ScoringPolicy,
) -> dict:

    configuration = (
        get_policy_configuration(policy)
    )

    return {
        "policy_id": policy.id,
        "workspace_id": policy.workspace_id,
        "name": policy.name,
        "version": policy.version,
        "is_active": policy.is_active,
        **configuration.to_dict(),
        "created_at": serialize_timestamp(
            policy.created_at
        ),
        "updated_at": serialize_timestamp(
            policy.updated_at
        ),
    }


def get_policy_snapshot(
    policy: ScoringPolicy,
) -> dict:

    configuration = (
        get_policy_configuration(policy)
    )

    return {
        "policy_id": policy.id,
        "workspace_id": policy.workspace_id,
        "name": policy.name,
        "version": policy.version,
        **configuration.to_dict(),
    }


def get_active_policy(
    db: Session,
    workspace_id: str,
) -> ScoringPolicy:

    workspace = require_workspace(
        db,
        workspace_id,
    )

    statement = (
        select(ScoringPolicy)
        .where(
            ScoringPolicy.workspace_id
            == workspace.id,
            ScoringPolicy.is_active.is_(True),
        )
    )

    policies = db.scalars(
        statement
    ).all()

    if not policies:

        raise ScoringPolicyNotFoundError(
            "No active scoring policy exists "
            "for this workspace."
        )

    if len(policies) != 1:

        raise ScoringPolicyIntegrityError(
            "Multiple active scoring policies "
            "exist for this workspace."
        )

    policy = policies[0]

    get_policy_configuration(policy)

    return policy


def get_policy(
    db: Session,
    workspace_id: str,
    policy_id: str,
) -> ScoringPolicy:

    workspace = require_workspace(
        db,
        workspace_id,
    )

    policy_id = normalize_identifier(
        policy_id,
        "policy_id",
    )

    statement = (
        select(ScoringPolicy)
        .where(
            ScoringPolicy.id == policy_id,
            ScoringPolicy.workspace_id
            == workspace.id,
        )
    )

    policy = db.scalars(
        statement
    ).one_or_none()

    if policy is None:

        raise ScoringPolicyNotFoundError(
            "Scoring policy not found."
        )

    get_policy_configuration(policy)

    return policy


def list_policies(
    db: Session,
    workspace_id: str,
) -> list[ScoringPolicy]:

    workspace = require_workspace(
        db,
        workspace_id,
    )

    statement = (
        select(ScoringPolicy)
        .where(
            ScoringPolicy.workspace_id
            == workspace.id
        )
        .order_by(
            ScoringPolicy.version.desc(),
            ScoringPolicy.id.asc(),
        )
    )

    policies = list(
        db.scalars(statement).all()
    )

    for policy in policies:

        get_policy_configuration(policy)

    return policies



def ensure_default_policy(
    db: Session,
    workspace_id: str,
) -> ScoringPolicy:
    """Create the initial policy only when no history exists.

    The caller owns the outer transaction.
    """

    workspace = require_workspace(
        db,
        workspace_id,
    )

    try:
        return get_active_policy(
            db,
            workspace.id,
        )

    except ScoringPolicyNotFoundError:
        pass

    existing_count = db.scalar(
        select(func.count())
        .select_from(ScoringPolicy)
        .where(
            ScoringPolicy.workspace_id
            == workspace.id
        )
    )

    if existing_count:

        # Recheck in case another initializer committed
        # between the preceding queries.
        try:
            return get_active_policy(
                db,
                workspace.id,
            )
        except ScoringPolicyNotFoundError:
            raise ScoringPolicyIntegrityError(
                "Policy history exists but no active "
                "scoring policy is available."
            ) from None

    configuration = (
        get_default_scoring_configuration()
    )

    policy = ScoringPolicy(
        workspace_id=workspace.id,
        name="Default scoring policy",
        version=1,
        is_active=True,
        **configuration.to_dict(),
    )

    try:

        with db.begin_nested():

            db.add(policy)

            db.flush()

    except IntegrityError as exc:

        # The savepoint has rolled back. If another
        # initializer won, reuse its active policy.
        try:

            return get_active_policy(
                db,
                workspace.id,
            )

        except ScoringPolicyNotFoundError:

            raise ScoringPolicyIntegrityError(
                "Unable to initialize scoring policy."
            ) from exc

    get_policy_configuration(policy)

    return policy



class ScoringPolicyConflictError(ScoringPolicyError):
    """The active policy changed during an update."""


UNSET = object()


def lock_policy_workspace(
    db: Session,
    workspace_id: str,
) -> Workspace:
    """Serialize policy writes within a workspace.

    The caller owns the transaction and must commit
    or roll back after the operation.
    """

    workspace_id = normalize_identifier(
        workspace_id,
        "workspace_id",
    )

    dialect = db.get_bind().dialect.name

    if dialect == "sqlite":

        # Acquire SQLite's write lock before reading
        # the current policy and its version history.
        db.execute(
            text(
                "UPDATE workspaces "
                "SET id = id "
                "WHERE id = :workspace_id"
            ),
            {"workspace_id": workspace_id},
        )

        return require_workspace(
            db,
            workspace_id,
        )

    statement = (
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    workspace = db.scalars(
        statement
    ).one_or_none()

    if workspace is None:
        raise ScoringWorkspaceNotFoundError(
            "Workspace not found."
        )

    return workspace


def validate_policy_name(name):

    if not isinstance(name, str):
        raise ScoringPolicyError(
            "Policy name must be a string."
        )

    name = name.strip()

    if not name:
        raise ScoringPolicyError(
            "Policy name cannot be empty."
        )

    if len(name) > 200:
        raise ScoringPolicyError(
            "Policy name cannot exceed 200 characters."
        )

    return name


def update_scoring_policy(
    db: Session,
    workspace_id: str,
    *,
    expected_policy_id: str,
    name=UNSET,
    weights=UNSET,
    thresholds=UNSET,
    minimum_overall_score=UNSET,
    minimum_confidence=UNSET,
) -> ScoringPolicy:
    """Create a new active policy version.

    Historical configurations are preserved.
    No changes are committed by this function.
    """

    expected_policy_id = normalize_identifier(
        expected_policy_id,
        "expected_policy_id",
    )

    workspace = lock_policy_workspace(
        db,
        workspace_id,
    )

    statement = (
        select(ScoringPolicy)
        .where(
            ScoringPolicy.workspace_id == workspace.id,
            ScoringPolicy.is_active.is_(True),
        )
        .execution_options(populate_existing=True)
    )

    current = db.scalars(
        statement
    ).one_or_none()

    if current is None:
        raise ScoringPolicyNotFoundError(
            "No active scoring policy exists."
        )

    if current.id != expected_policy_id:
        raise ScoringPolicyConflictError(
            "The active scoring policy has changed. "
            "Reload the current policy before updating."
        )

    original = get_policy_configuration(
        current
    ).to_dict()

    proposed = {
        "weights": (
            original["weights"]
            if weights is UNSET else weights
        ),
        "thresholds": (
            original["thresholds"]
            if thresholds is UNSET else thresholds
        ),
        "minimum_overall_score": (
            original["minimum_overall_score"]
            if minimum_overall_score is UNSET
            else minimum_overall_score
        ),
        "minimum_confidence": (
            original["minimum_confidence"]
            if minimum_confidence is UNSET
            else minimum_confidence
        ),
    }

    configuration = validate_scoring_configuration(
        **proposed
    ).to_dict()

    proposed_name = validate_policy_name(
        current.name if name is UNSET else name
    )

    if (
        configuration == original
        and proposed_name == current.name
    ):
        return current

    latest_version = db.scalar(
        select(func.max(ScoringPolicy.version))
        .where(
            ScoringPolicy.workspace_id == workspace.id
        )
    )

    if latest_version is None:
        raise ScoringPolicyIntegrityError(
            "Unable to determine policy version."
        )

    new_policy = ScoringPolicy(
        workspace_id=workspace.id,
        name=proposed_name,
        version=latest_version + 1,
        is_active=True,
        **configuration,
    )

    try:

        with db.begin_nested():

            current.is_active = False

            # Deactivate the old policy before inserting
            # the new one to satisfy the unique index.
            db.flush()

            db.add(new_policy)

            db.flush()

    except IntegrityError as exc:

        raise ScoringPolicyConflictError(
            "Unable to activate a new scoring policy. "
            "Reload the current policy and retry."
        ) from exc

    return new_policy
