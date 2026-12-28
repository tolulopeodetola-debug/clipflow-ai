"""One review decision across profile settings, policy controls and workers."""
from dataclasses import replace

from app.models import ContentProfile
from app.services.autopilot_config import deserialize_autopilot_configuration, get_default_autopilot_configuration


def apply_review_mode(config, mode):
    human = mode == "human_review"
    return {**config, "enabled": False, "human_review_required": human,
            "automatic_approval_enabled": not human}


def paused_policy(db, workspace_id):
    profile = db.get(ContentProfile, workspace_id)
    return apply_review_mode(get_default_autopilot_configuration().to_dict(),
                             profile.review_mode if profile else "hybrid_autopilot")


def effective_policy(db, policy):
    config = deserialize_autopilot_configuration(policy.configuration)
    profile = db.get(ContentProfile, policy.workspace_id)
    # An older profile may have been edited before policy synchronization existed.
    if profile and profile.review_mode == "human_review":
        return replace(config, human_review_required=True, automatic_approval_enabled=False)
    return config
