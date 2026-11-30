
import httpx

from uuid import uuid4


BASE_URL = "http://directory:8000"

PHOTO_ID = f"integration-test-{uuid4().hex}"

photo = {
    "photo_id": PHOTO_ID,
    "store_locations": ["store1", "store2"],
    "filename": "integration-test.png",
    "content_type": "image/webp",
    "metadata": {
        "sizes": ["full", "thumb"]
    }
}


with httpx.Client(
    timeout=5,
    trust_env=False
) as client:

    print("\n1. Register metadata")

    response = client.post(
        f"{BASE_URL}/directory",
        json=photo
    )

    print(response.status_code)
    print(response.text)

    assert response.status_code == 201

    try:

        print("\n2. First metadata read")

        response = client.get(
            f"{BASE_URL}/directory/{PHOTO_ID}"
        )

        print(response.status_code)
        print(response.text)

        assert response.status_code == 200

        assert response.json()["photo_id"] == PHOTO_ID

        print("\n3. Second metadata read")

        response = client.get(
            f"{BASE_URL}/directory/{PHOTO_ID}"
        )

        print(response.status_code)

        assert response.status_code == 200

    finally:

        print("\n4. Delete metadata")

        response = client.delete(
            f"{BASE_URL}/directory/{PHOTO_ID}"
        )

        print(response.status_code)

        assert response.status_code == 204

    print("\n5. Read deleted metadata")

    response = client.get(
        f"{BASE_URL}/directory/{PHOTO_ID}"
    )

    print(response.status_code)
    print(response.text)

    assert response.status_code == 404

    print("\nAll directory integration tests passed.")

