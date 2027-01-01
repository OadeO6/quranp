"""What a caller does, with the public API and nothing else."""

from typing import Any

import httpx
from programs import IN_THE_END, eventually


def upload(http: httpx.Client, body: bytes, kind: str = "audio") -> str:
    """Register, upload and confirm a file, in as many parts as the backend says."""
    message = {"kind": kind, "size": len(body), "content_type": "audio/wav"}
    new = http.post("/v1/files", json=message).json()
    parts = new["upload"].get("parts")
    if parts is None:
        link = new["upload"]
        assert httpx.put(link["url"], content=body, headers=link["headers"]).is_success
        confirmed = http.post(f"/v1/files/{new['file']}/complete")
    else:
        tags = []
        for part in parts:
            piece = body[part["first_byte"] : part["first_byte"] + part["size"]]
            sent = httpx.put(part["url"], content=piece, headers=part["headers"])
            assert sent.is_success, sent.text
            tags.append({"number": part["number"], "etag": sent.headers["ETag"]})
        confirmed = http.post(f"/v1/files/{new['file']}/complete", json={"parts": tags})
    assert confirmed.json()["state"] == "uploaded", confirmed.text
    return str(new["file"])


def ask(http: httpx.Client, file: str, mode: str = "cpu", **headers: str) -> str:
    """Ask for processing."""
    message = {"file": file, "mode": mode}
    answer = http.post("/v1/requests", json=message, headers=headers)
    assert answer.status_code == 202, answer.text
    return str(answer.json()["id"])


def over(http: httpx.Client, request: str, within: float = IN_THE_END) -> dict[str, Any]:
    """Follow a request to its end, which on a busy machine takes long."""
    seen: dict[str, Any] = {}

    def is_over() -> bool:
        seen.update(http.get(f"/v1/requests/{request}").json())
        return "poll_after" not in seen or seen["state"] in {"done", "failed", "cancelled"}

    try:
        eventually(f"{request} is over", is_over, within)
    except AssertionError as error:
        message = f"{error}; it is {seen}"
        raise AssertionError(message) from None
    return dict(http.get(f"/v1/requests/{request}").json())
