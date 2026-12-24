from dataclasses import dataclass


ENROLLMENT_RESERVE_PERCENT = 20


@dataclass(frozen=True)
class AutopilotBatchAllocation:

    approvals: int
    enrollments: int

    @property
    def total(self):

        return self.approvals + self.enrollments


def allocate_autopilot_batch(
    *,
    limit,
    available_approvals,
    available_enrollments,
    prefer_enrollment=False,
):

    if type(limit) is not int or not 1 <= limit <= 1000:

        raise ValueError("Invalid batch limit.")

    for value in (
        available_approvals,
        available_enrollments,
    ):

        if type(value) is not int or value < 0:

            raise ValueError("Invalid available work count.")

    if type(prefer_enrollment) is not bool:

        raise ValueError("Invalid priority preference.")

    if limit == 1:

        if available_enrollments and (
            prefer_enrollment
            or not available_approvals
        ):

            return AutopilotBatchAllocation(0, 1)

        return AutopilotBatchAllocation(
            min(available_approvals, 1),
            0,
        )

    reserve = max(
        1,
        limit * ENROLLMENT_RESERVE_PERCENT // 100,
    )

    approvals = min(
        available_approvals,
        limit - reserve,
    )

    enrollments = min(
        available_enrollments,
        limit - approvals,
    )

    approvals = min(
        available_approvals,
        limit - enrollments,
    )

    return AutopilotBatchAllocation(
        approvals=approvals,
        enrollments=enrollments,
    )
