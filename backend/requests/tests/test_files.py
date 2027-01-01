"""Registering a file, uploading it, confirming it."""

import asyncio
from datetime import timedelta

import psycopg
import pytest
import yaml
from fakes import FakeStorage, MovableClock
from sqlalchemy import PoolProxiedConnection
from sqlalchemy.dialects.postgresql.psycopg import PGDialectAsync_psycopg
from support import REPOSITORY, Caller, refused

from quran_engine.audio import EXTRACTOR_VERSION
from quranp_backend.files import store
from quranp_backend.files.rules import (
    FileKind,
    check_arrival,
    check_registration,
    extract_pool,
    place_of,
)
from quranp_backend.files.tables import FileRow
from quranp_backend.platform.database import Tx, make_engine, make_unit_of_work
from quranp_backend.platform.errors import (
    ConflictError,
    InvalidError,
    OperationError,
    TooLargeError,
    UnavailableError,
)
from quranp_backend.platform.storage import PartTag, StoredObject

VIDEO = {"kind": "raw_video", "size": 100, "content_type": "video/mp4"}
SOUND = {"kind": "audio", "size": 10, "content_type": "audio/mp4"}


async def register(caller: Caller, message: dict[str, object]) -> dict[str, object]:
    answer = await caller.post("/v1/files", message)
    assert answer.status_code == 201, answer.text
    new: dict[str, object] = answer.json()
    return new


async def upload(
    caller: Caller, storage: FakeStorage, message: dict[str, object]
) -> dict[str, object]:
    """Register, upload and confirm a file."""
    new = await register(caller, message)
    link = new["upload"]
    assert isinstance(link, dict)
    storage.upload(
        link["url"], size=int(str(message["size"])), content_type=str(message["content_type"])
    )
    answer = await caller.post(f"/v1/files/{new['file']}/complete")
    assert answer.status_code == 200, answer.text
    confirmed: dict[str, object] = answer.json()
    return confirmed


async def test_a_file_goes_from_registered_to_uploaded(
    guest: Caller, storage: FakeStorage, clock: MovableClock, rows: psycopg.Connection
) -> None:
    new = await register(guest, VIDEO)
    place = f"videos/{new['video']}/{new['file']}"
    assert new["state"] == "registered"
    assert new["upload"] == {
        "method": "PUT",
        "url": f"https://storage.test/{place}?works_for=86460",
        "headers": {"Content-Type": "video/mp4", "Content-Length": "100"},
        "expires_at": (clock.now() + timedelta(hours=24)).isoformat().replace("+00:00", "Z"),
    }
    storage.upload(f"https://storage.test/{place}", size=100, content_type="video/mp4", etag='"x"')
    confirmed = (await guest.post(f"/v1/files/{new['file']}/complete")).json()
    assert confirmed["state"] == "uploaded"
    assert (await guest.get(f"/v1/files/{new['file']}")).json() == confirmed
    assert rows.execute("SELECT place, etag FROM files.file").fetchall() == [(place, '"x"')]


async def test_what_arrived_must_be_what_was_announced(guest: Caller, storage: FakeStorage) -> None:
    new = await register(guest, VIDEO)
    complete = f"/v1/files/{new['file']}/complete"
    url = new["upload"]["url"]  # type: ignore[index]  # it is a dictionary
    assert refused(await guest.post(complete), 409, "file_not_uploaded")
    storage.upload(url, size=99, content_type="video/mp4")
    assert refused(await guest.post(complete), 409, "file_differs")
    storage.upload(url, size=100, content_type="video/webm")
    assert refused(await guest.post(complete), 409, "file_differs")
    assert (await guest.get(f"/v1/files/{new['file']}")).json()["state"] == "registered"


async def test_somebody_elses_file_is_not_found(
    guest: Caller, other_guest: Caller, operator: Caller, storage: FakeStorage
) -> None:
    mine = await upload(guest, storage, VIDEO)
    file = f"/v1/files/{mine['file']}"
    missing = await other_guest.get("/v1/files/f_" + "a" * 26)
    for answer in (await other_guest.get(file), await other_guest.post(f"{file}/complete")):
        assert refused(answer, 404, "not_found")
        # Nothing tells a file of somebody else from one that never was.
        assert answer.json() == missing.json()
    joining = await other_guest.post("/v1/files", SOUND | {"video": mine["video"]})
    assert refused(joining, 404, "not_found")
    assert (await operator.get(file)).json() == mine


async def test_an_operators_own_files_are_not_for_guests(operator: Caller, guest: Caller) -> None:
    new = await register(operator, VIDEO)
    assert refused(await guest.get(f"/v1/files/{new['file']}"), 404, "not_found")


async def test_a_video_has_one_file_of_each_kind(guest: Caller, storage: FakeStorage) -> None:
    video = (await upload(guest, storage, VIDEO))["video"]
    sound = await upload(guest, storage, SOUND | {"video": video})
    assert sound["video"] == video
    second = await guest.post("/v1/files", SOUND | {"video": video})
    assert refused(second, 409, "video_has_this_kind")


async def test_of_two_uploads_of_one_kind_the_first_confirmed_counts(
    guest: Caller, storage: FakeStorage
) -> None:
    video = (await register(guest, VIDEO))["video"]
    both = [await register(guest, SOUND | {"video": video}) for _ in range(2)]
    for new in both:
        storage.upload(new["upload"]["url"], size=10, content_type="audio/mp4")  # type: ignore[index]  # it is a dictionary
    answers = await asyncio.gather(
        *(guest.post(f"/v1/files/{new['file']}/complete") for new in both)
    )
    assert sorted(answer.status_code for answer in answers) == [200, 409]


async def test_ten_confirmations_at_once_are_one(
    guest: Caller, storage: FakeStorage, rows: psycopg.Connection
) -> None:
    new = await register(guest, VIDEO)
    storage.upload(new["upload"]["url"], size=100, content_type="video/mp4")  # type: ignore[index]  # it is a dictionary
    answers = await asyncio.gather(
        *(guest.post(f"/v1/files/{new['file']}/complete") for _ in range(10))
    )
    assert {answer.status_code for answer in answers} == {200}
    assert len({answer.content for answer in answers}) == 1
    assert rows.execute("SELECT state FROM files.file").fetchall() == [("uploaded",)]


async def test_a_confirmation_isnt_changed_by_a_later_one(
    guest: Caller, database: str, clock: MovableClock
) -> None:
    """The link still works after the confirmation, so a late one may see other content."""
    new = await register(guest, VIDEO)
    engine = make_engine(database)
    uow = make_unit_of_work(engine, clock)
    file = str(new["file"])
    async with uow() as tx:
        first = await store.mark_uploaded(tx, file, etag="first")
        assert first is not None
    async with uow() as tx:
        assert await store.mark_uploaded(tx, file, etag="second") is None
        found = await store.find_file(tx, file)
        assert found is not None
        assert found[0].etag == "first"
    await engine.dispose()


LARGE = VIDEO | {"size": 100_000_001}
PART = 16_000_000


async def test_a_large_file_comes_in_parts(
    guest: Caller, storage: FakeStorage, rows: psycopg.Connection
) -> None:
    new = await register(guest, LARGE)
    upload = new["upload"]
    assert isinstance(upload, dict)
    parts = upload["parts"]
    assert [part["number"] for part in parts] == [1, 2, 3, 4, 5, 6, 7]
    assert [part["first_byte"] for part in parts] == [n * PART for n in range(7)]
    assert [part["size"] for part in parts] == [PART] * 6 + [100_000_001 - 6 * PART]
    assert parts[6]["headers"] == {"Content-Length": str(parts[6]["size"])}

    complete = f"/v1/files/{new['file']}/complete"
    tags = [{"number": part["number"], "etag": f'"t{part["number"]}"'} for part in parts]
    (here,) = storage.uploads.values()
    for part in parts[:-1]:
        here.arrives(part["number"], part["size"], f'"t{part["number"]}"')
    # The last part didn't get through. Only that one has to be sent again.
    assert refused(await guest.post(complete, {"parts": tags}), 409, "parts_differ")
    assert refused(await guest.post(complete, {"parts": tags[:-1]}), 400, "invalid")
    assert refused(await guest.post(complete), 400, "invalid")
    here.arrives(7, parts[6]["size"], '"t7"')
    confirmed = await guest.post(complete, {"parts": tags[::-1]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["state"] == "uploaded"
    assert (await guest.post(complete, {"parts": tags})).json() == confirmed.json()
    assert rows.execute("SELECT etag FROM files.file").fetchall() == [('"whole-1"',)]


async def test_an_upload_that_was_finished_but_not_noted_is_confirmed_later(
    guest: Caller, storage: FakeStorage
) -> None:
    """As after a crash between the two."""
    new = await register(guest, LARGE)
    ((upload, here),) = storage.uploads.items()
    sizes = [PART] * 6 + [100_000_001 - 6 * PART]
    tags = [PartTag(number, f'"{number}"') for number in range(1, 8)]
    for tag, size in zip(tags, sizes, strict=True):
        here.arrives(tag.number, size, tag.etag)
    await storage.finish_parts(here.place, upload, tags)
    message = {"parts": [{"number": tag.number, "etag": tag.etag} for tag in tags]}
    answer = await guest.post(f"/v1/files/{new['file']}/complete", message)
    assert answer.json()["state"] == "uploaded"


async def test_a_registration_that_fails_leaves_no_upload_behind(
    guest: Caller, other_guest: Caller, storage: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = (await register(guest, VIDEO))["video"]
    joining = await other_guest.post("/v1/files", LARGE | {"video": video})
    assert refused(joining, 404, "not_found")

    async def fail(*_: object) -> None:
        raise UnavailableError("the database went away")

    monkeypatch.setattr(store, "add_file", fail)
    assert refused(await guest.impatient().post("/v1/files", LARGE), 503, "unavailable")
    assert storage.uploads == {}


async def test_an_upload_somebody_may_know_isnt_dropped(
    guest: Caller,
    storage: FakeStorage,
    rows: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The commit arrived, but its answer didn't, so nobody here can say whether it did."""
    add_file, do_commit = store.add_file, PGDialectAsync_psycopg.do_commit
    breaks: list[object] = []

    async def add_file_and_break_later(tx: Tx, row: FileRow) -> None:
        await add_file(tx, row)
        raw = await (await tx.session.connection()).get_raw_connection()
        breaks.append(raw.dbapi_connection)

    def lose_the_answer(dialect: PGDialectAsync_psycopg, connection: PoolProxiedConnection) -> None:
        do_commit(dialect, connection)  # type: ignore[no-untyped-call]  # SQLAlchemy's own
        if connection.dbapi_connection in breaks:
            raise psycopg.OperationalError("the connection broke")

    monkeypatch.setattr(store, "add_file", add_file_and_break_later)
    monkeypatch.setattr(PGDialectAsync_psycopg, "do_commit", lose_the_answer)
    answer = await guest.impatient().post("/v1/files", LARGE)
    assert refused(answer, 503, "unavailable")
    assert rows.execute("SELECT upload FROM files.file").fetchall() == [("upload-1",)]
    assert list(storage.uploads) == ["upload-1"]


async def test_a_repeated_registration_begins_one_upload(
    guest: Caller, storage: FakeStorage
) -> None:
    key = "k" * 22
    answers = [await guest.post("/v1/files", LARGE, key=key) for _ in range(2)]
    assert answers[0].json() == answers[1].json()
    at_once = await asyncio.gather(
        *(guest.post("/v1/files", LARGE, key="m" * 22) for _ in range(5))
    )
    assert len({answer.content for answer in at_once}) == 1
    assert len(storage.uploads) == 2


@pytest.mark.parametrize("etag", ["", "a b", "a\nb", "é", "x" * 1025])
async def test_a_tag_that_no_header_could_hold_is_refused(guest: Caller, etag: str) -> None:
    new = (await guest.post("/v1/files", VIDEO)).json()
    parts = {"parts": [{"number": 1, "etag": etag}]}
    answer = await guest.post(f"/v1/files/{new['file']}/complete", parts)
    assert refused(answer, 422, "invalid")


async def test_the_queue_for_our_extractor_is_one_that_jobline_knows() -> None:
    config = yaml.safe_load((REPOSITORY / "config/jobline.yaml").read_text())
    pool = extract_pool(EXTRACTOR_VERSION)
    assert pool in config["pools"]
    assert pool in config["kinds"]["extract"]["pools"]


async def test_parts_make_no_sense_for_a_file_with_one_link(
    guest: Caller, storage: FakeStorage
) -> None:
    new = await register(guest, VIDEO)
    storage.upload(new["upload"]["url"], size=100, content_type="video/mp4")  # type: ignore[index]  # it is a dictionary
    named = {"parts": [{"number": 1, "etag": '"x"'}]}
    answer = await guest.post(f"/v1/files/{new['file']}/complete", named)
    assert refused(answer, 400, "invalid")


async def test_storage_trouble_is_ours_and_can_be_tried_again(
    guest: Caller, storage: FakeStorage
) -> None:
    new = await register(guest, VIDEO)
    storage.broken = True
    answer = await guest.impatient().post(f"/v1/files/{new['file']}/complete")
    assert refused(answer, 503, "unavailable")


@pytest.mark.parametrize(
    ("message", "status", "code"),
    [
        (VIDEO | {"size": 2_000_000_001}, 413, "file_too_large"),
        (VIDEO | {"size": 0}, 422, "invalid"),
        (VIDEO | {"size": 2**70}, 422, "invalid"),
        (VIDEO | {"kind": "text"}, 422, "invalid"),
        (VIDEO | {"video": "v_\x00"}, 422, "invalid"),
        (VIDEO | {"video": "v_" + "a" * 26}, 404, "not_found"),
        (VIDEO | {"content_type": "audio/mp4"}, 400, "invalid"),
        (VIDEO | {"content_type": "video/mp4\r\nX-Evil: 1"}, 400, "invalid"),
        (VIDEO | {"name": "my holiday"}, 422, "invalid"),
        (None, 422, "invalid"),
    ],
)
async def test_bad_registrations_are_refused(
    guest: Caller, message: object, status: int, code: str
) -> None:
    assert refused(await guest.post("/v1/files", message), status, code)


async def test_the_largest_file_still_fits(guest: Caller) -> None:
    new = await register(guest, VIDEO | {"size": 2_000_000_000})
    assert len(new["upload"]["parts"]) == 125  # type: ignore[index]  # it is a dictionary
    assert "url" in str((await register(guest, VIDEO | {"size": 100_000_000}))["upload"])


@pytest.mark.parametrize("file", ["%00", "f_%00", "f_" + "A" * 26, "x" * 500])
async def test_ids_that_cant_be_ours_are_refused(guest: Caller, file: str) -> None:
    assert (await guest.get(f"/v1/files/{file}")).status_code in {404, 422}


def test_rules_of_registration() -> None:
    check_registration(FileKind.SILENT_VIDEO, size=1, content_type="video/quicktime", largest=1)
    check_registration(FileKind.AUDIO, size=1, content_type="audio/x-m4a", largest=1)
    for kind, size, content_type, error in (
        (FileKind.AUDIO, 2, "audio/mp4", TooLargeError),
        (FileKind.AUDIO, 0, "audio/mp4", InvalidError),
        (FileKind.AUDIO, 1, "video/mp4", InvalidError),
        (FileKind.RAW_VIDEO, 1, "video/", InvalidError),
        (FileKind.RAW_VIDEO, 1, "video/mp4; codecs=x", InvalidError),
        (FileKind.RAW_VIDEO, 1, "Video/mp4", InvalidError),
    ):
        with pytest.raises(error):
            check_registration(kind, size=size, content_type=content_type, largest=1)


def test_rules_of_arrival() -> None:
    stored = StoredObject(size=1, content_type="audio/mp4", etag="e")
    assert check_arrival(stored, size=1, content_type="audio/mp4") is stored
    for found in (None, StoredObject(2, "audio/mp4", "e"), StoredObject(1, "audio/ogg", "e")):
        with pytest.raises(ConflictError):
            check_arrival(found, size=1, content_type="audio/mp4")
    assert place_of("v_1", "f_2") == "videos/v_1/f_2"
    assert issubclass(ConflictError, OperationError)
