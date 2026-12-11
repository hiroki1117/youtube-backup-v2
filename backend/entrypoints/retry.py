import os

from usecases.admin_recovery import AdminRecovery, parse_request
from wiring import get_service


def handler(event, context):
    mode, data = parse_request(event)
    service = get_service()
    if mode == "retry":
        return service.retry_failed()
    recovery = AdminRecovery(
        service.videos, service.jobs, service._submit_attempt, os.environ["BACKUP_BACKET"]
    )
    if mode == "plan":
        return recovery.plan(data)
    if mode == "retry_all":
        return recovery.retry_all(
            should_stop=lambda: (
                context is not None and context.get_remaining_time_in_millis() < 30_000
            )
        )
    return recovery.apply(data)
