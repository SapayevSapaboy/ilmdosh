from typing import Protocol

import aioboto3
from botocore.config import Config

from app.config import Settings
from app.crypto import Cipher, cipher_of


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


class Storage(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes: ...

    async def delete(self, *keys: str) -> None: ...


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._bucket = settings.s3_bucket

    async def put(self, key: str, data: bytes) -> None:
        async with s3_client(self._settings) as s3:
            await s3.put_object(Bucket=self._bucket, Key=key, Body=data)

    async def get(self, key: str) -> bytes:
        async with s3_client(self._settings) as s3:
            response = await s3.get_object(Bucket=self._bucket, Key=key)
            async with response["Body"] as body:
                return await body.read()

    async def delete(self, *keys: str) -> None:
        """A key that does not exist is not an error."""
        async with s3_client(self._settings) as s3:
            for key in keys:
                await s3.delete_object(Bucket=self._bucket, Key=key)


class EncryptedStorage:
    """The storage sees neither the words nor the kind of a file."""

    def __init__(self, storage: Storage, cipher: Cipher) -> None:
        self._storage = storage
        self._cipher = cipher

    async def put(self, key: str, data: bytes) -> None:
        await self._storage.put(key, self._cipher.encrypt(data, key))

    async def get(self, key: str) -> bytes:
        return self._cipher.decrypt(await self._storage.get(key), key)

    async def delete(self, *keys: str) -> None:
        await self._storage.delete(*keys)


def file_cipher(settings: Settings) -> Cipher:
    return cipher_of(settings, "files")


def open_storage(settings: Settings) -> EncryptedStorage:
    return EncryptedStorage(S3Storage(settings), file_cipher(settings))
