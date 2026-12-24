"""Two ports, two faces."""

from starlette.types import Receive, Scope, Send

from quranp_backend.app import TwoDoors


async def test_each_port_has_its_app() -> None:
    seen: list[str] = []

    def door(name: str):  # type: ignore[no-untyped-def]  # noqa: ANN202
        async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
            seen.append(name)

        return app

    doors = TwoDoors(door("public"), door("internal"), 8001)
    for port in (8000, 8001, 443):
        await doors({"type": "http", "server": ("h", port)}, None, None)  # type: ignore[arg-type]  # not used
    assert seen == ["public", "internal", "public"]
