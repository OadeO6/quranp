"""What tests leave on a Postgres server that many runs share."""

import subprocess
import sys

import psycopg

from jobline_testing.databases import Databases

A_RUN = """
import sys, time
from jobline_testing.databases import Databases
run = Databases(sys.argv[1])
print(run.new(), flush=True)
time.sleep(600)
"""


def test_a_killed_run_leaves_nothing_for_long(postgres: str, databases: Databases) -> None:
    def there(address: str) -> bool:
        with psycopg.connect(f"{postgres}/postgres") as connection:
            name = address.rsplit("/", 1)[1]
            query = "SELECT FROM pg_database WHERE datname = %s"
            return connection.execute(query, (name,)).rowcount == 1

    ours = databases.new()
    with subprocess.Popen(  # noqa: S603  # fixed arguments
        [sys.executable, "-c", A_RUN, postgres], stdout=subprocess.PIPE, text=True
    ) as other:
        assert other.stdout is not None
        theirs = other.stdout.readline().strip()
        try:
            with Databases(postgres) as next_run:
                its_own = next_run.new()
                # Nobody takes from the living.
                assert [there(ours), there(theirs), there(its_own)] == [True, True, True]
            assert not there(its_own)
        finally:
            other.kill()
    # Postgres notices a moment later that nobody holds the lock any more.
    while there(theirs):
        with Databases(postgres):
            pass
    assert there(ours)
    databases.drop(ours)
    assert not there(ours)
