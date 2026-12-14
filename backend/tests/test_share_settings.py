from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from api import share_settings

PARAMETER = "/youtube-backup-sharing/signing-key"


@pytest.fixture
def ssm(monkeypatch):
    monkeypatch.setenv("VIDEO_SHARE_SIGNING_KEY_PARAMETER", PARAMETER)
    share_settings._secure_key.cache_clear()
    client = Mock()
    monkeypatch.setattr(share_settings, "_ssm", lambda: client)
    yield client
    share_settings._secure_key.cache_clear()


def test_reads_only_the_named_secure_string_and_refreshes_after_one_minute(ssm, monkeypatch):
    ssm.get_parameter.side_effect = [
        {"Parameter": {"Type": "SecureString", "Value": "old" * 12}},
        {"Parameter": {"Type": "SecureString", "Value": "new" * 12}},
    ]
    now = [0]
    monkeypatch.setattr(share_settings.time, "monotonic", lambda: now[0])
    assert share_settings.video_share_signing_key() == "old" * 12
    now[0] = 59
    assert share_settings.video_share_signing_key() == "old" * 12
    ssm.get_parameter.assert_called_once_with(Name=PARAMETER, WithDecryption=True)
    now[0] = 60
    assert share_settings.video_share_signing_key() == "new" * 12
    assert ssm.get_parameter.call_count == 2


@pytest.mark.parametrize("fault", ["missing", "plain"])
def test_missing_or_plaintext_parameter_does_not_fall_back(ssm, monkeypatch, fault):
    monkeypatch.setenv("VIDEO_SHARE_SIGNING_KEY", "local" * 12)
    if fault == "missing":
        ssm.get_parameter.side_effect = ClientError(
            {"Error": {"Code": "ParameterNotFound"}}, "GetParameter"
        )
    else:
        ssm.get_parameter.return_value = {"Parameter": {"Type": "String", "Value": "plain" * 12}}
    assert share_settings.video_share_signing_key() == ""
    assert share_settings.video_share_signing_key() == ""
    assert ssm.get_parameter.call_count == 1


def test_lambda_does_not_use_local_key(monkeypatch):
    monkeypatch.delenv("VIDEO_SHARE_SIGNING_KEY_PARAMETER", raising=False)
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "video")
    monkeypatch.setenv("VIDEO_SHARE_SIGNING_KEY", "local" * 12)
    assert share_settings.video_share_signing_key() == ""
