from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.dependencies import get_service
from repositories.videos import VideoRepository
from usecases.shares import SHARE_LIFETIMES

URL = "https://www.youtube.com/watch?v=abcdefghijk"
VIDEO = "/videos/abcdefghijk"
ISSUE = VIDEO + "/shares"
REDEEM = "/share/{token}"


def open_share(viewer, token):
    return viewer.get(REDEEM.format(token=token), follow_redirects=False)


@pytest.fixture
def apps(service, monkeypatch):
    monkeypatch.setenv("VIDEO_SHARE_SIGNING_KEY", "test-key-only-" + "x" * 32)
    monkeypatch.setenv("BACKEND_LOCAL_TOKEN", "local-auth")
    service.register(URL)
    service.videos.items["abcdefghijk"]["upload_status"] = "complete"
    app = create_app()
    app.dependency_overrides[get_service] = lambda: service
    with (
        TestClient(app, headers={"Authorization": "Bearer local-auth"}) as owner,
        TestClient(app) as viewer,
    ):
        yield owner, viewer


@pytest.mark.parametrize("lifetime", [None, *SHARE_LIFETIMES])
def test_issue_and_anonymous_playback_at_end_of_window(apps, service, lifetime):
    owner, viewer = apps
    now = service.clock()
    response = owner.post(ISSUE, json={} if lifetime is None else {"lifetime": lifetime})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    link = response.json()
    expected = now + SHARE_LIFETIMES[lifetime or "5m"]
    assert datetime.fromisoformat(link["expires_at"]).timestamp() == expected
    # Even a 30-day link works just before day 30; each S3 URL has its own much shorter TTL.
    service.clock = lambda: expected - 4
    response = open_share(viewer, link["token"])
    assert response.status_code == 302
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["location"] == "https://local-preview.invalid/abcdefghijk"
    assert response.headers["referrer-policy"] == "no-referrer"
    service.clock = lambda: expected
    expired = open_share(viewer, link["token"])
    assert expired.status_code == 404
    assert "期限が切れています" in expired.text
    assert "location" not in expired.headers
    assert expired.headers["cache-control"] == "no-store"
    assert link["token"] not in expired.text


def test_only_redeem_is_public(apps):
    owner, viewer = apps
    for path in ["/videos", VIDEO, VIDEO + "/playback_url", VIDEO + "/comments"]:
        assert viewer.get(path).status_code == 401
    assert viewer.post(ISSUE, json={}).status_code == 401
    assert viewer.delete(VIDEO).status_code == 401
    assert owner.get(VIDEO + "/playback_url").json()["expires_in"] == 3600
    schema = owner.app.openapi()["paths"]
    assert schema[ISSUE.replace("abcdefghijk", "{video_id}")]["post"]["security"]
    assert "security" not in schema[REDEEM]["get"]


def test_reject_bad_expiry_and_incomplete_or_unconfigured_video(apps, service, monkeypatch):
    owner, viewer = apps
    for lifetime in [300, None, "7d", "0", "365d"]:
        assert owner.post(ISSUE, json={"lifetime": lifetime}).status_code == 422
    assert owner.post("/videos/not_here/shares", json={}).status_code == 404
    service.videos.items["abcdefghijk"]["upload_status"] = "init"
    assert owner.post(ISSUE, json={}).status_code == 409
    monkeypatch.delenv("VIDEO_SHARE_SIGNING_KEY")
    assert owner.post(ISSUE, json={}).status_code == 503
    assert open_share(viewer, "bad").status_code == 503


def test_tampering_does_not_look_up_video(apps, service, monkeypatch):
    owner, viewer = apps
    token = owner.post(ISSUE, json={}).json()["token"]
    id_, expires, fingerprint, signature = token.split(".")
    get = Mock(side_effect=AssertionError("invalid token reached repository"))
    monkeypatch.setattr(service.videos, "get", get)
    for bad in [
        "garbage",
        f"another.{expires}.{fingerprint}.{signature}",
        f"{id_}.{int(expires) + 86400}.{fingerprint}.{signature}",
        f"{id_}.{expires}.{'0' * 64}.{signature}",
    ]:
        assert open_share(viewer, bad).status_code == 404
    get.assert_not_called()


def test_deleted_or_replaced_backup_never_redeems_old_link(apps, service):
    owner, viewer = apps
    token = owner.post(ISSUE, json={}).json()["token"]
    row = service.videos.items["abcdefghijk"]
    row["deletion_token"] = "pending"
    assert open_share(viewer, token).status_code == 404
    del service.videos.items["abcdefghijk"]
    assert open_share(viewer, token).status_code == 404
    row.pop("deletion_token")
    row["request_timestamp"] = str(int(row["request_timestamp"]) + 1)
    service.videos.items["abcdefghijk"] = row
    assert open_share(viewer, token).status_code == 404


def test_shared_s3_url_uses_limited_lifetime_and_is_not_cacheable(apps, service, monkeypatch):
    owner, viewer = apps
    session = Mock()
    generate = session.client.return_value.generate_presigned_url
    generate.return_value = "https://s3.example.test/example"
    repository = VideoRepository(session)
    monkeypatch.setattr(service.videos, "playback_url", repository.playback_url)
    token = owner.post(ISSUE, json={"lifetime": "30d"}).json()["token"]
    response = open_share(viewer, token)
    assert response.status_code == 302
    assert response.headers["location"] == generate.return_value
    generate.assert_called_once_with(
        "get_object",
        Params={
            "Bucket": "local-preview",
            "Key": service.video("abcdefghijk")["s3fullpath"].split("://", 1)[1].split("/", 1)[1],
            "ResponseCacheControl": "private, no-store",
            "ResponseContentDisposition": "inline",
        },
        ExpiresIn=3600,
    )


def test_presigning_is_bounded_by_link_time(apps, service, monkeypatch):
    owner, viewer = apps
    signed = Mock(return_value="https://s3.example.test/video.mp4")
    monkeypatch.setattr(service.videos, "playback_url", signed)
    link = owner.post(ISSUE, json={}).json()
    expires = datetime.fromisoformat(link["expires_at"]).timestamp()
    service.clock = lambda: expires - 3
    assert open_share(viewer, link["token"]).status_code == 302
    assert signed.call_args.kwargs == {"expires_in": 3, "shared": True}


def test_cli_follows_redirect_to_video_bytes_without_login(apps, service, monkeypatch):
    from fastapi import Response

    owner, viewer = apps
    video_bytes = bytes.fromhex("00000018667479706d703432")  # synthetic media signature
    signed_url = "http://testserver/example-storage/private-video.mp4"
    monkeypatch.setattr(service.videos, "playback_url", Mock(return_value=signed_url))

    @viewer.app.get("/example-storage/private-video.mp4")
    def fake_storage():
        return Response(video_bytes, media_type="video/mp4")

    link = owner.post(ISSUE, json={}).json()
    result = viewer.get(REDEEM.format(token=link["token"]), follow_redirects=True)
    assert result.history[0].status_code == 302
    assert result.headers["content-type"] == "video/mp4"
    assert result.content == video_bytes
