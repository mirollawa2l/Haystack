
import asyncio
import httpx

from uuid import uuid4
from fastapi import HTTPException

from frontend.clients import InternalClient
from frontend.directory_client import DirectoryClient
from frontend.models import DirectoryRegistration


async def main():

    photo_id = uuid4().hex
    request_id = uuid4().hex

    async with httpx.AsyncClient(
        timeout=5.0,
        trust_env=False
    ) as http_client:

        internal = InternalClient(http_client)

        directory = DirectoryClient(internal)

        registration = DirectoryRegistration(
            photo_id=photo_id,
            store_locations=["store1", "store2"],
            content_type="image/webp"
        )

        print("1. Registering metadata")

        registered = await directory.register(
            registration,
            request_id
        )

        print(registered.model_dump())

        try:

            print("\n2. Retrieving metadata")

            retrieved = await directory.get(
                photo_id,
                request_id
            )

            assert retrieved.photo_id == photo_id
            assert retrieved.status == "active"

            print(retrieved.model_dump())

            print("\n3. Reading metadata again")

            await directory.get(
                photo_id,
                request_id
            )

            print("Second read successful")

        finally:

            print("\n4. Deleting metadata")

            await directory.delete(
                photo_id,
                request_id
            )

            print("Deletion successful")

        print("\n5. Checking deleted photo")

        try:

            await directory.get(
                photo_id,
                request_id
            )

        except HTTPException as exc:

            assert exc.status_code == 404

            print("Deleted photo correctly returns 404")

        else:

            raise AssertionError(
                "Deleted photo is still accessible"
            )

        print("\nDirectory integration test passed.")


if __name__ == "__main__":
    asyncio.run(main())
