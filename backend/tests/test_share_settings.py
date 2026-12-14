from unittest.mock import Mock

from botocore.exceptions import ClientError

from api.share_settings import get_share_repository
from repositories.video_shares import DynamoVideoShares


def test_setting_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv("VIDEO_SHARE_TABLE_NAME", raising=False)
    assert get_share_repository() is None
    monkeypatch.setenv("VIDEO_SHARE_TABLE_NAME", "ConfiguredShareTable")
    assert get_share_repository().table_name == "ConfiguredShareTable"


def test_dynamodb_adapter_reads_strongly_and_conditions_writes():
    session = Mock()
    repo = DynamoVideoShares("TestShareTable", session)
    table = session.resource.return_value.Table.return_value
    item = {"share_id": "digest", "video_id": "video", "issuer": "owner", "expires_at": 1234}
    assert repo.create(item)
    table.put_item.assert_called_once_with(
        Item=item, ConditionExpression="attribute_not_exists(share_id)"
    )
    table.get_item.return_value = {"Item": item}
    assert repo.get("digest") == item
    table.get_item.assert_called_once_with(Key={"share_id": "digest"}, ConsistentRead=True)
    assert repo.revoke("digest", "video", "owner", 123)
    assert table.update_item.call_args.kwargs["ConditionExpression"] == (
        "attribute_exists(share_id) AND video_id=:video AND issuer=:issuer"
    )
    condition_failed = {"Error": {"Code": "ConditionalCheckFailedException"}}
    table.update_item.side_effect = ClientError(condition_failed, "UpdateItem")
    table.put_item.side_effect = ClientError(condition_failed, "PutItem")
    assert not repo.revoke("digest", "video", "other-actor", 123)
    assert not repo.create(item)
