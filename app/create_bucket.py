import asyncio

from botocore.exceptions import ClientError

from app.config import Settings, get_settings
from app.storage import s3_client


async def create_bucket(settings: Settings) -> None:
    async with s3_client(settings) as s3:
        try:
            await s3.head_bucket(Bucket=settings.s3_bucket)
        except ClientError as exc:
            if exc.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
                raise
            await s3.create_bucket(Bucket=settings.s3_bucket)


if __name__ == "__main__":
    asyncio.run(create_bucket(get_settings()))
