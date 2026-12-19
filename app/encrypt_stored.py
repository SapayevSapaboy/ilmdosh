"""Encrypts what was saved before encryption: python -m app.encrypt_stored

The services must be stopped. Can be run again: encrypted files and codes are left as they are.
"""

import asyncio

from sqlalchemy import URL, select

from app.config import Settings, get_settings
from app.crypto import MAGIC, TEXT_PREFIX, Cipher, panel_cipher
from app.db import transaction
from app.models import Admin
from app.storage import S3Storage, file_cipher, s3_client


async def encrypt_codes(url: URL, cipher: Cipher) -> int:
    count = 0
    async with transaction(url) as session:
        for admin in await session.scalars(select(Admin).with_for_update()):
            if not admin.totp_secret.startswith(TEXT_PREFIX):
                admin.totp_secret = cipher.encrypt_text(admin.totp_secret, admin.login)
                count += 1
    return count


async def encrypt_files(settings: Settings, prefix: str = "") -> int:
    storage, cipher, keys, count = S3Storage(settings), file_cipher(settings), [], 0
    async with s3_client(settings) as s3:
        pages = s3.get_paginator("list_objects_v2")
        async for page in pages.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
            keys += [item["Key"] for item in page.get("Contents", [])]
    for key in keys:
        data = await storage.get(key)
        if data.startswith(MAGIC):
            continue
        sealed = cipher.encrypt(data, key)
        if cipher.decrypt(sealed, key) != data:
            raise RuntimeError("the encrypted copy differs")
        await storage.put(key, sealed)
        count += 1
    return count


async def main() -> None:
    settings = get_settings()
    codes = await encrypt_codes(settings.database_url, panel_cipher(settings))
    print(f"Encrypted: {await encrypt_files(settings)} files, {codes} codes of the panel")


if __name__ == "__main__":
    asyncio.run(main())
