import aioboto3
from botocore.config import Config

from app.config import Settings


def s3_client(settings: Settings):
    """Return an async context manager that yields an S3 client."""
    return aioboto3.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key.get_secret_value(),
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
        config=Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 2}),
    )
