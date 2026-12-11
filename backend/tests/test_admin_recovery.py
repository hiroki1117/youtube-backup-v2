from unittest.mock import Mock

import pytest

from entrypoints import retry
from repositories.jobs import ActiveDownloads, JobRepository

URL = "https://www.youtube.com/watch?v=abcdefghijk"
VIDEO_ID = "abcdefghijk"


@pytest.fixture
def state(service, monkeypatch):
    monkeypatch.setenv("BACKUP_BACKET", "local-preview")
    monkeypatch.setattr(retry, "get_service", lambda: service)
    service.jobs.active_downloads = Mock(return_value=ActiveDownloads())
    service.register(URL)
    video = service.videos.items[VIDEO_ID]
    del service.jobs.items[video["batch_job_id"]]
    return video


def plan():
    return retry.handler({"mode": "plan"}, None)["items"][0]


def apply(token):
    return retry.handler(
        {"mode": "apply", "legacy_writers_paused": True, "selected": {VIDEO_ID: token}},
        None,
    )["items"][0]["state"]


def test_admin_plan_is_read_only_and_selected_apply_is_idempotent(service, state):
    before = state.copy()
    entry = plan()
    assert entry["state"] == "ready"
    assert state == before
    assert service.jobs.submissions == 1

    assert apply(entry["token"]) == "submitted"
    assert service.jobs.submissions == 2
    assert state["video_id"] == before["video_id"]
    assert state["backup_attempt_id"] != before["backup_attempt_id"]
    assert apply(entry["token"]) == "active_job"
    assert service.jobs.submissions == 2


@pytest.mark.parametrize(
    ("changed_to", "expected"),
    [
        ("stored", "stored_needs_completion_review"),
        ("active", "active_job"),
        ("new_attempt", "plan_changed"),
        ("ambiguous_submission", "submission_needs_reconciliation"),
    ],
)
def test_admin_apply_rechecks_evidence(service, state, changed_to, expected):
    token = plan()["token"]
    if changed_to == "stored":
        service.videos.has_object = Mock(return_value=True)
    elif changed_to == "active":
        service.jobs.active_downloads.return_value = ActiveDownloads(filenames={VIDEO_ID})
    elif changed_to == "new_attempt":
        state["backup_attempt_id"] = "another-attempt"
    else:
        del state["batch_job_id"]
        state["backup_state"] = "submission_unknown"
    assert apply(token) == expected
    assert service.jobs.submissions == 1


def test_admin_apply_requires_paused_legacy_writers(service, state):
    with pytest.raises(ValueError, match="legacy_writers_paused"):
        retry.handler({"mode": "apply", "selected": {VIDEO_ID: plan()["token"]}}, None)
    assert service.jobs.submissions == 1


def test_admin_does_not_apply_if_batch_inventory_fails(service, state):
    token = plan()["token"]
    service.jobs.active_downloads.side_effect = RuntimeError("incomplete inventory")
    with pytest.raises(RuntimeError, match="incomplete inventory"):
        apply(token)
    assert service.jobs.submissions == 1


def test_active_downloads_check_both_queues_all_states_and_pages(monkeypatch):
    monkeypatch.setenv("JOB_QUEUE_NAME", "new")
    monkeypatch.setenv("RECOVERY_LEGACY_QUEUE", "old")
    repo = JobRepository(session=Mock())
    repo.batch = Mock()
    paginator = repo.batch.get_paginator.return_value
    paginator.paginate.side_effect = lambda **args: (
        [{"jobSummaryList": []}, {"jobSummaryList": [{"jobId": "legacy-job"}]}]
        if args == {"jobQueue": "old", "jobStatus": "RUNNING"}
        else [{"jobSummaryList": []}]
    )
    repo.batch.describe_jobs.return_value = {
        "jobs": [
            {
                "jobId": "legacy-job",
                "status": "RUNNING",
                "container": {
                    "environment": [
                        {"name": "URL", "value": URL},
                        {"name": "FILENAME", "value": VIDEO_ID},
                    ]
                },
            }
        ]
    }
    result = repo.active_downloads()
    assert result == ActiveDownloads(job_ids={"legacy-job"}, urls={URL}, filenames={VIDEO_ID})
    assert {c.kwargs["jobQueue"] for c in paginator.paginate.call_args_list} == {"old", "new"}
    assert paginator.paginate.call_count == 10
