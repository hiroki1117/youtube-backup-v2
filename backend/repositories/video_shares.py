"""Access only the dedicated share table; the reusable bearer token is never persisted."""

from functools import cached_property

import boto3
from botocore.exceptions import ClientError


class DynamoVideoShares:
    def __init__(self, table_name: str, session=None):
        self.table_name = table_name
        self.session = session

    @cached_property
    def table(self):
        return (self.session or boto3.Session()).resource("dynamodb").Table(self.table_name)

    def create(self, item: dict) -> bool:
        try:
            self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(share_id)")
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def get(self, share_id: str) -> dict | None:
        # Revocation is effective for subsequent requests, even during replica convergence.
        return self.table.get_item(Key={"share_id": share_id}, ConsistentRead=True).get("Item")

    def revoke(self, share_id: str, video_id: str, issuer: str, now: int) -> bool:
        try:
            self.table.update_item(
                Key={"share_id": share_id},
                ConditionExpression=(
                    "attribute_exists(share_id) AND video_id=:video AND issuer=:issuer"
                ),
                UpdateExpression="SET revoked_at=if_not_exists(revoked_at,:now)",
                ExpressionAttributeValues={":video": video_id, ":issuer": issuer, ":now": now},
            )
            return True
        except ClientError as error:
            if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise
