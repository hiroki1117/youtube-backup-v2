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


def retry_all(context=None):
    return retry.handler({"mode": "retry_all", "legacy_writers_paused": True}, context)


def test_retry_all_needs_no_ids_or_tokens_and_has_no_100_candidate_cap(service, state):
    for index in range(102):
        video_id = f"{index:011}"
        video = service.videos.make_video(f"https://youtu.be/{video_id}", int(service.clock()))
        assert service.videos.insert(video)

    assert retry_all() == {
        "mode": "retry_all",
        "all_checked": True,
        "checked": 103,
        "started": 103,
        "skipped": 0,
        "skip_reasons": {},
        "stopped": None,
    }
    repeated = retry_all()
    assert repeated["started"] == 0
    assert repeated["skip_reasons"] == {"active_job": 103}


def test_retry_all_handles_failed_tracked_and_skips_existing_object(service, state):
    service.register("https://youtu.be/12345678901")
    failed_id = service.video("12345678901")["batch_job_id"]
    service.jobs.items[failed_id]["status"] = "FAILED"
    service.videos.has_object = Mock(side_effect=lambda video: video["video_id"] == VIDEO_ID)

    out = retry_all()
    assert out["started"] == 1
    assert out["skip_reasons"] == {"stored_needs_completion_review": 1}
    assert service.video("12345678901")["batch_job_id"] != failed_id
    assert service.video(VIDEO_ID)["batch_job_id"] == state["batch_job_id"]


def test_retry_all_reports_lambda_time_limit_without_claiming_more(service, state):
    context = Mock()
    context.get_remaining_time_in_millis.return_value = 1000

    out = retry_all(context)
    assert not out["all_checked"]
    assert out["started"] == 0
    assert out["checked"] == 0
    assert out["stopped"] == {"reason": "lambda_time_budget", "video_id": VIDEO_ID}
    assert service.jobs.submissions == 1


def test_retry_all_stops_without_resubmitting_an_ambiguous_send(service, state):
    service.jobs.submit = Mock(side_effect=TimeoutError("unknown submission"))
    out = retry_all()
    assert not out["all_checked"]
    assert out["started"] == 0
    assert out["stopped"] == {"reason": "submission_needs_reconciliation", "video_id": VIDEO_ID}
    assert service.video(VIDEO_ID)["backup_state"] == "submission_unknown"
    assert retry_all()["skip_reasons"] == {"submission_needs_reconciliation": 1}
    assert service.jobs.submit.call_count == 1


def test_retry_all_is_explicit_and_rejects_unspecified_legacy_writers(service, state):
    with pytest.raises(ValueError, match="legacy_writers_paused"):
        retry.handler({"mode": "retry_all"}, None)
    assert service.jobs.submissions == 1
