package store_test

import (
	"errors"
	"testing"
	"time"

	"jobline/server/internal/store"
	"jobline/server/internal/store/storetest"
)

func TestMigrationsRunOnceAndAreNoticedWhenMissing(t *testing.T) {
	pool := storetest.New(t)
	if err := store.CheckMigrated(t.Context(), pool); err != nil {
		t.Errorf("a migrated database was refused: %v", err)
	}
	if err := store.Migrate(t.Context(), pool); err != nil {
		t.Errorf("migrating again: %v", err)
	}
	if _, err := pool.Exec(t.Context(), "DELETE FROM goose_db_version WHERE version_id > 0"); err != nil {
		t.Fatal(err)
	}
	if err := store.CheckMigrated(t.Context(), pool); !errors.Is(err, store.ErrNotMigrated) {
		t.Errorf("got %v", err)
	}
}

func TestPartitionsCoverTheMonthsAheadAcrossANewYear(t *testing.T) {
	pool := storetest.New(t)
	insert := func(at time.Time) error {
		_, err := pool.Exec(t.Context(), "INSERT INTO job_event (job_id, attempt, kind, at, data) VALUES (1, 0, 'x', $1, '{}')", at)
		return err
	}
	december := time.Date(2026, 12, 31, 23, 59, 59, 999_999_000, time.UTC)
	for range 2 { // the second time finds everything there
		if err := store.EnsurePartitions(t.Context(), pool, december); err != nil {
			t.Fatal(err)
		}
	}
	for _, at := range []time.Time{
		time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC), december, december.Add(time.Microsecond),
		time.Date(2027, 2, 28, 23, 0, 0, 0, time.UTC),
	} {
		if err := insert(at); err != nil {
			t.Errorf("%s: %v", at, err)
		}
	}
	if err := insert(time.Date(2027, 3, 1, 0, 0, 0, 0, time.UTC)); err == nil {
		t.Error("the third month ahead shouldn't exist yet, or this test proves nothing")
	}
}

func TestTimesComeBackAsTheyWereWritten(t *testing.T) {
	pool := storetest.New(t)
	written := time.Date(2026, 12, 24, 10, 0, 0, 123_456_000, time.UTC)
	queries := store.New(pool)
	if err := queries.SaveCredential(t.Context(), store.SaveCredentialParams{Name: "a", Role: "client", KeyHash: []byte{1}, CreatedAt: written}); err != nil {
		t.Fatal(err)
	}
	found, err := queries.FindCredential(t.Context(), []byte{1})
	if err != nil {
		t.Fatal(err)
	}
	if found.CreatedAt != written {
		t.Errorf("got %#v, want %#v", found.CreatedAt, written)
	}
}
