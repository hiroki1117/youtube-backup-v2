from unittest.mock import Mock

import pytest

from entrypoints import retry
from entrypoints.scrapbox_scan import scan_scrapbox
from repositories.videos import VideoRepository
from usecases.models import DomainError

URL = "https://www.youtube.com/watch?v=abcdefghijk"


def event_for(video, *, path=None, event_time="2026-10-12T00:01:00Z"):
    target = path or video["s3fullpath"] + ".mp4"
    bucket, key = target[5:].split("/", 1)
    return {
        "Records": [
            {
                "eventName": "ObjectCreated:Put",
                "eventTime": event_time,
                "s3": {"bucket": {"name": bucket}, "object": {"key": key}},
            }
        ]
    }


def test_failed_retry_separates_attempts_and_rejects_old_events(service):
    service.register(URL)
    previous = service.video("abcdefghijk")
    service.jobs.items[previous["batch_job_id"]]["status"] = "FAILED"
    result, started = service.start("abcdefghijk")
    assert started and result.batch_job_id != previous["batch_job_id"]
    current = service.video("abcdefghijk")
    assert current["backup_attempt_id"] != previous["backup_attempt_id"]
    assert current["s3fullpath"] != previous["s3fullpath"]
    assert service.complete_records(event_for(previous))["updated"] == 0
    assert service.complete_records(event_for(current))["updated"] == 1
    assert service.complete_records(event_for(current))["updated"] == 0
    assert service.backup("abcdefghijk").state == "complete"
    assert service.start("abcdefghijk")[1] is False


def test_deleted_record_is_not_recreated_and_multirecord_events(service):
    service.register(URL)
    current = service.video("abcdefghijk")
    event = event_for(current)
    event["Records"].insert(0, {"eventName": "ObjectRemoved:Delete"})
    assert service.complete_records(event)["updated"] == 1
    service.delete("abcdefghijk")
    assert service.complete_records(event)["updated"] == 0
    assert service.videos.get("abcdefghijk") is None


def test_old_wrong_bucket_and_missing_time_events(service):
    service.register(URL)
    current = service.video("abcdefghijk")
    assert (
        service.complete_records(event_for(current, event_time="2020-01-01T00:00:00Z"))["updated"]
        == 0
    )
    event = event_for(current)
    event["Records"][0]["s3"]["bucket"]["name"] = "other-bucket"
    assert service.complete_records(event)["updated"] == 0
    event = event_for(current)
    event["Records"][0].pop("eventTime")
    assert service.complete_records(event)["updated"] == 0


def test_unknown_submission_never_retries_automatically(service):
    service.jobs.submit = Mock(side_effect=TimeoutError("ambiguous AWS transport failure"))
    with pytest.raises(DomainError, match="submission_needs_reconciliation"):
        service.register(URL)
    assert service.video("abcdefghijk")["backup_state"] == "submission_unknown"
    with pytest.raises(DomainError, match="submission_needs_reconciliation"):
        service.start("abcdefghijk")
    assert service.jobs.submit.call_count == 1
    assert service.retry_failed() == {
        "started": 0,
        "skipped": 1,
        "skip_reasons": {"submission_needs_reconciliation": 1},
        "limit_reached": False,
    }


def test_job_attachment_failure_does_not_resubmit(service):
    service.videos.attach_job = Mock(
        side_effect=RuntimeError("write failed after accepted submission")
    )
    with pytest.raises(DomainError):
        service.register(URL)
    assert service.jobs.submissions == 1
    with pytest.raises(DomainError):
        service.start("abcdefghijk")
    assert service.jobs.submissions == 1


def test_completion_before_job_attachment_is_preserved(service):
    original = service.jobs.submit

    def submit(video, attempt):
        service.complete_records(event_for(video))
        return original(video, attempt)

    service.jobs.submit = submit
    service.register(URL)
    assert service.backup("abcdefghijk").state == "complete"
    assert service.video("abcdefghijk").get("batch_job_id")


def test_legacy_records_untouched_and_retry_only_failed_jobs(service):
    service.register(URL)
    tracked = service.video("abcdefghijk")
    legacy = {**tracked, "video_id": "legacy-video", "title": "existing legacy title"}
    for key in ["batch_job_id", "backup_attempt_id", "backup_state"]:
        legacy.pop(key)
    service.videos.items["legacy-video"] = legacy.copy()
    assert service.backup("legacy-video").state == "legacy_untracked"
    with pytest.raises(DomainError, match="legacy_job_untracked"):
        service.start("legacy-video")
    assert service.retry_failed() == {
        "started": 0,
        "skipped": 2,
        "skip_reasons": {"submitted": 1, "legacy_job_untracked": 1},
        "limit_reached": False,
    }
    assert service.videos.items["legacy-video"] == legacy
    service.jobs.items[tracked["batch_job_id"]]["status"] = "FAILED"
    assert service.retry_failed() == {
        "started": 1,
        "skipped": 1,
        "skip_reasons": {"legacy_job_untracked": 1},
        "limit_reached": False,
    }
    # An untracked legacy record that never produced an object can be dismissed.
    service.cancel("legacy-video")
    assert service.videos.get("legacy-video") is None


def test_concurrent_completion_blocks_retry_claim(service):
    service.register(URL)
    tracked = service.video("abcdefghijk")
    service.jobs.items[tracked["batch_job_id"]]["status"] = "FAILED"
    original = service.videos.claim

    def claim(video, attempt, path, now):
        service.complete_records(event_for(video))
        return original(video, attempt, path, now)

    service.videos.claim = claim
    with pytest.raises(DomainError, match="concurrent_change"):
        service.start("abcdefghijk")
    assert service.jobs.submissions == 1
    assert service.backup("abcdefghijk").state == "complete"


def test_missing_job_and_deletion_lock_block_mutations(service):
    service.register(URL)
    current = service.video("abcdefghijk")
    service.jobs.items.pop(current["batch_job_id"])
    assert service.backup("abcdefghijk").state == "job_unknown"
    with pytest.raises(DomainError):
        service.start("abcdefghijk")
    service.videos.items["abcdefghijk"]["deletion_token"] = "reconciliation-required"
    with pytest.raises(DomainError, match="deletion_needs_reconciliation"):
        service.video("abcdefghijk")
    assert service.complete_records(event_for(current))["updated"] == 0


def test_scrapbox_duplicate_urls_share_registration_path(service):
    source = Mock()
    source.video_urls.return_value = [URL, URL]
    assert scan_scrapbox(service, source) == {"started": 1, "existing": 1}
    assert service.jobs.submissions == 1


def test_negative_video_id_and_encoded_s3_key(service):
    service.register("https://youtu.be/-abcdefghij")
    video = service.video("-abcdefghij")
    assert video["s3fullpath"].endswith("ABCXYZ-abcdefghij")
    assert service.complete_records(event_for(video))["updated"] == 1
    assert service.video("-abcdefghij")["video_id"] == "-abcdefghij"


def test_natural_workaround_prefix_keeps_existing_id(service):
    service.register("https://youtu.be/ABCXYZ-abcd")
    video = service.video("ABCXYZ-abcd")
    assert service.complete_records(event_for(video))["updated"] == 1
    assert service.video("ABCXYZ-abcd")["video_id"] == "ABCXYZ-abcd"


def test_failed_job_with_uploaded_object_and_delayed_event_is_not_deleted(service):
    service.register("https://youtu.be/abcdefghijk")
    video = service.video("abcdefghijk")
    actual_path = video["s3fullpath"] + ".mp4"
    objects = {actual_path}
    original_delete = service.videos.delete

    def delete(item, token, **kwargs):
        objects.discard(item["s3fullpath"])
        original_delete(item, token, **kwargs)

    service.videos.delete = Mock(side_effect=delete)
    service.videos.has_object = Mock(return_value=True)
    service.jobs.items[video["batch_job_id"]]["status"] = "FAILED"
    with pytest.raises(DomainError, match="backup_object_needs_reconciliation"):
        service.cancel("abcdefghijk")
    service.videos.delete.assert_not_called()
    assert service.videos.get("abcdefghijk") == video
    assert objects == {actual_path}
    # Late completion resolves the exact object. Only then may deletion remove both.
    assert service.complete_records(event_for(video))["updated"] == 1
    assert service.video("abcdefghijk")["s3fullpath"] == actual_path
    service.delete("abcdefghijk")
    assert not objects
    assert service.videos.get("abcdefghijk") is None


def test_cancel_stops_active_job_and_scheduled_retry_cannot_restart_it(service):
    service.register(URL)
    video = service.video("abcdefghijk")
    job_id = video["batch_job_id"]
    service.jobs.terminate = Mock(wraps=service.jobs.terminate)
    service.cancel("abcdefghijk")
    service.jobs.terminate.assert_called_once_with(job_id, "Cancelled by the user")
    assert service.videos.get("abcdefghijk") is None
    assert service.retry_failed() == {
        "started": 0,
        "skipped": 0,
        "skip_reasons": {},
        "limit_reached": False,
    }
    assert service.jobs.submissions == 1
    # The same URL can be registered again afterwards.
    assert service.register(URL)[1] is True


def test_cancel_failed_job_removes_record_without_terminating(service):
    service.register(URL)
    video = service.video("abcdefghijk")
    service.jobs.items[video["batch_job_id"]]["status"] = "FAILED"
    service.jobs.terminate = Mock()
    service.cancel("abcdefghijk")
    service.jobs.terminate.assert_not_called()
    assert service.videos.get("abcdefghijk") is None


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (lambda s, v: s.jobs.items[v["batch_job_id"]].update(status="SUCCEEDED"), "backup_object"),
        (lambda s, v: s.jobs.items.pop(v["batch_job_id"]), "job_needs_reconciliation"),
        (lambda s, v: s.jobs.items[v["batch_job_id"]].update(status="WEIRD"), "job_needs"),
        (lambda s, v: s.videos.has_object.__setattr__("return_value", True), "backup_object"),
    ],
)
def test_cancel_is_refused_when_the_outcome_is_not_certain(service, setup, code):
    service.register(URL)
    video = service.video("abcdefghijk")
    service.videos.has_object = Mock(return_value=False)
    setup(service, video)
    service.jobs.terminate = Mock()
    with pytest.raises(DomainError, match=code):
        service.cancel("abcdefghijk")
    assert service.videos.get("abcdefghijk") == video


@pytest.mark.parametrize(
    ("state", "code"),
    [
        ("submitting", "concurrent_change"),
        ("submission_unknown", "submission_needs_reconciliation"),
    ],
)
def test_cancel_is_refused_while_a_submission_is_unresolved(service, state, code):
    service.register(URL)
    video = service.video("abcdefghijk")
    service.videos.items["abcdefghijk"].pop("batch_job_id")
    service.videos.items["abcdefghijk"]["backup_state"] = state
    with pytest.raises(DomainError, match=code):
        service.cancel("abcdefghijk")
    assert service.videos.get("abcdefghijk") is not None
    assert video["backup_attempt_id"]


def test_cancel_loses_to_a_concurrent_retry(service):
    service.register(URL)
    video = service.video("abcdefghijk")
    service.jobs.items[video["batch_job_id"]]["status"] = "FAILED"
    original = service.videos.has_object

    def retry_claims_meanwhile(item):
        service.start("abcdefghijk")
        return original(item)

    service.videos.has_object = retry_claims_meanwhile
    with pytest.raises(DomainError, match="concurrent_change"):
        service.cancel("abcdefghijk")
    assert service.videos.get("abcdefghijk") is not None


def test_delete_and_cancel_are_separate_operations(service):
    service.register(URL)
    with pytest.raises(DomainError, match="backup_not_complete"):
        service.delete("abcdefghijk")
    assert service.videos.get("abcdefghijk") is not None
    video = service.video("abcdefghijk")
    assert service.complete_records(event_for(video))["updated"] == 1
    with pytest.raises(DomainError, match="backup_already_complete"):
        service.cancel("abcdefghijk")
    assert service.videos.get("abcdefghijk") is not None


def test_refused_cancel_does_not_stop_the_job(service):
    # The S3 check runs before the job is stopped, so a refusal cannot leave a stopped job
    # that the scheduled retry would then restart.
    service.register(URL)
    video = service.video("abcdefghijk")
    service.videos.has_object = Mock(return_value=True)
    service.jobs.terminate = Mock()
    with pytest.raises(DomainError, match="backup_object_needs_reconciliation"):
        service.cancel("abcdefghijk")
    service.jobs.terminate.assert_not_called()
    assert service.jobs.items[video["batch_job_id"]]["status"] == "SUBMITTED"


def test_tiktok_share_link_registers_the_video_once(service):
    video_url = "https://www.tiktok.com/@example.user/video/7684271790369099040"
    service.videos.redirects["https://vt.tiktok.com/ZSgQrPP3P/"] = video_url + "?_r=1"
    registration, started = service.register("https://vt.tiktok.com/ZSgQrPP3P/")
    assert started
    assert registration.video.video_id == "7684271790369099040"
    assert registration.video.platform == "tiktok"
    assert registration.video.video_url == video_url
    registration, started = service.register(video_url)
    assert not started and registration.already_registered
    assert service.jobs.submissions == 1


def test_retry_reaches_failed_jobs_after_more_than_100_blocked_videos(service):
    def add_video(video_id):
        url = f"https://www.youtube.com/watch?v={video_id}"
        video = service.videos.make_video(url, int(service.clock()))
        service.videos.insert(video)

    for index in range(105):
        add_video(f"{index:011}")
    service.register(URL)
    previous = service.video("abcdefghijk")
    service.jobs.items[previous["batch_job_id"]]["status"] = "FAILED"

    assert service.retry_failed() == {
        "started": 1,
        "skipped": 105,
        "skip_reasons": {"legacy_job_untracked": 105},
        "limit_reached": False,
    }
    assert service.backup("abcdefghijk").batch_job_id != previous["batch_job_id"]


def test_retry_submission_limit_and_continuation_on_next_run(service):
    for video_id in ("abcdefghijk", "12345678901"):
        service.register(f"https://www.youtube.com/watch?v={video_id}")
        job = service.video(video_id)["batch_job_id"]
        service.jobs.items[job]["status"] = "FAILED"

    assert service.retry_failed(limit=1) == {
        "started": 1,
        "skipped": 0,
        "skip_reasons": {},
        "limit_reached": True,
    }
    assert service.retry_failed(limit=1) == {
        "started": 1,
        "skipped": 1,
        "skip_reasons": {"submitted": 1},
        "limit_reached": False,
    }


@pytest.mark.parametrize("reason", ["missing", "running", "wrong_target", "stored", "ok"])
def test_recover_legacy_requires_matching_failed_job_and_no_object(service, reason):
    video = service.videos.make_video(URL, int(service.clock()))
    assert service.videos.insert(video)
    path, filename = video["s3fullpath"].rsplit("/", 1)
    old_id = "00000000-0000-0000-0000-000000000001"
    if reason != "missing":
        service.jobs.items[old_id] = {
            "status": "RUNNING" if reason == "running" else "FAILED",
            "container": {
                "environment": [
                    {"name": "URL", "value": URL},
                    {"name": "S3PATH", "value": path + "/"},
                    {
                        "name": "FILENAME",
                        "value": "other" if reason == "wrong_target" else filename,
                    },
                ]
            },
        }
    service.videos.has_object = Mock(return_value=reason == "stored")

    if reason != "ok":
        errors = {
            "missing": "legacy_job_not_confirmed_failed",
            "running": "legacy_job_not_confirmed_failed",
            "wrong_target": "legacy_job_does_not_match",
            "stored": "backup_object_already_exists",
        }
        with pytest.raises(DomainError, match=errors[reason]):
            service.recover_legacy(video["video_id"], old_id)
        assert service.video(video["video_id"]) == video
        assert service.jobs.submissions == 0
    else:
        result, started = service.recover_legacy(video["video_id"], old_id)
        assert started and result.batch_job_id != old_id
        current = service.video(video["video_id"])
        assert "/attempts/" in current["s3fullpath"]
        assert current["video_id"] == video["video_id"]
        assert current["title"] == video["title"]
        with pytest.raises(DomainError, match="not_an_untracked_legacy_backup"):
            service.recover_legacy(video["video_id"], old_id)
        assert service.jobs.submissions == 1


def test_retry_lambda_follows_dynamodb_cursor(service, monkeypatch):
    old = service.videos.make_video("https://youtu.be/12345678901", int(service.clock()))
    service.videos.insert(old)
    service.register(URL)
    failed = service.video("abcdefghijk")
    service.jobs.items[failed["batch_job_id"]]["status"] = "FAILED"

    cursor = {"video_id": old["video_id"], "backupdate": old["backupdate"], "upload_status": "init"}
    repository = VideoRepository(session=Mock())
    repository.table = Mock()
    repository.table.query.side_effect = [
        {"Items": [{"video_id": old["video_id"]}], "LastEvaluatedKey": cursor},
        {"Items": [{"video_id": failed["video_id"]}]},
    ]
    service.videos.iterate = repository.iterate
    monkeypatch.setattr(retry, "get_service", lambda: service)

    assert retry.handler({}, None) == {
        "started": 1,
        "skipped": 1,
        "skip_reasons": {"legacy_job_untracked": 1},
        "limit_reached": False,
    }
    assert repository.table.query.call_args_list[1].kwargs["ExclusiveStartKey"] == cursor
