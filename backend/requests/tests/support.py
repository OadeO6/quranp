"""What the tests share beside fixtures."""

import asyncio
import base64
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

import httpx
from fastapi import FastAPI
from pydantic import SecretStr

from quranp_backend.platform.settings import Config, Environment, Settings, StorageSettings

REPOSITORY = Path(__file__).parents[3]
EVENTS_SECRET = "whsec_" + base64.b64encode(b"a secret of at least 24 bytes").decode()
OPERATOR_KEY = "qo_" + "for-tests-only-" * 3
NOWHERE = "http://127.0.0.1:9"  # the discard port: nobody answers


def settings_for(database: str, *, jobline: str = NOWHERE) -> Settings:
    return Settings(
        environment=Environment(
            config=REPOSITORY / "config/backend.yaml",
            bundle=None,
            database_url=SecretStr(database),
            jobline_url=jobline,
            jobline_key=SecretStr("jl_test"),
            jobline_events_secret=SecretStr(EVENTS_SECRET),
            build="test-build",
        ),
        storage=StorageSettings(
            endpoint=NOWHERE,
            region="auto",
            access_key="k",
            secret_key=SecretStr("s"),
            bucket="b",
        ),
        config=Config.load(REPOSITORY / "config/backend.yaml"),
    )


async def patiently(
    call: Callable[[], Awaitable[httpx.Response]], seconds: float = 60
) -> httpx.Response:
    """Call again while the answer is 503, as the app and Jobline do.

    On a busy machine that is a right answer. A test that wants to see it has no patience.
    """
    enough = time.monotonic() + seconds
    while (answer := await call()).status_code == 503 and time.monotonic() < enough:
        await asyncio.sleep(0.1)
    return answer


@dataclass
class Caller:
    """Somebody who calls the API."""

    http: httpx.AsyncClient
    token: str | None = None
    patience: float = 60
    """Seconds for which a call is made again while the answer is 503."""

    async def call(
        self, method: str, path: str, message: object = None, *, key: str | None = None
    ) -> httpx.Response:
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if key:
            headers["Idempotency-Key"] = key
        return await patiently(
            lambda: self.http.request(method, path, json=message, headers=headers), self.patience
        )

    def impatient(self) -> "Caller":
        """Return the same caller, who takes the first answer."""
        return replace(self, patience=0)

    async def get(self, path: str) -> httpx.Response:
        return await self.call("GET", path)

    async def post(
        self, path: str, message: object = None, *, key: str | None = None
    ) -> httpx.Response:
        return await self.call("POST", path, message, key=key)


def client_of(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://backend.test")


async def new_guest(stranger: Caller) -> Caller:
    answer = await stranger.post("/v1/guests")
    return Caller(stranger.http, answer.json()["token"])


def refused(answer: httpx.Response, status: int, code: str) -> bool:
    """Whether an answer is a problem of this kind."""
    problem = answer.json()
    return (
        answer.status_code == status
        and answer.headers["Content-Type"] == "application/problem+json"
        and (problem["status"], problem["code"]) == (status, code)
    )


async def until_the_operator_is_known(http: httpx.AsyncClient) -> None:
    """Wait until `/readyz` tells an operator the details. It takes the first look at the key only
    if that comes quickly, and a busy machine isn't quick."""
    async with asyncio.timeout(60):
        headers = {"Authorization": f"Bearer {OPERATOR_KEY}"}
        while "checks" not in (await http.get("/readyz", headers=headers)).json():
            await asyncio.sleep(0.1)
