"""What the tests share beside fixtures."""

import base64
import secrets
from dataclasses import dataclass
from pathlib import Path

import httpx
import psycopg
from fastapi import FastAPI
from psycopg import sql
from pydantic import SecretStr

from quranp_backend.platform.settings import Config, Environment, Settings, StorageSettings

REPOSITORY = Path(__file__).parents[3]
EVENTS_SECRET = "whsec_" + base64.b64encode(b"a secret of at least 24 bytes").decode()
OPERATOR_KEY = "qo_" + "for-tests-only-" * 3
NOWHERE = "http://127.0.0.1:9"  # the discard port: nobody answers


def new_database(postgres: str, template: str = "template1") -> str:
    name = f"test_{secrets.token_hex(6)}"
    with psycopg.connect(f"{postgres}/test", autocommit=True) as connection:
        create = sql.SQL("CREATE DATABASE {} TEMPLATE {}")
        connection.execute(create.format(sql.Identifier(name), sql.Identifier(template)))
    return f"{postgres}/{name}"


def settings_for(database: str, *, jobline: str = NOWHERE) -> Settings:
    return Settings(
        environment=Environment(
            config=REPOSITORY / "config/backend.yaml",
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


@dataclass
class Caller:
    """Somebody who calls the API."""

    http: httpx.AsyncClient
    token: str | None = None

    async def call(
        self, method: str, path: str, message: object = None, *, key: str | None = None
    ) -> httpx.Response:
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if key:
            headers["Idempotency-Key"] = key
        return await self.http.request(method, path, json=message, headers=headers)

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
