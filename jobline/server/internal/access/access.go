// Package access knows who is calling: each client and each worker has a key of
// its own, of which only a hash is kept.
package access

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"

	"jobline/server/internal/clock"
	"jobline/server/internal/store"
)

// Role is what a key may be used for.
type Role string

// The roles.
const (
	Client Role = "client"
	Worker Role = "worker"
)

// Caller is whoever a key belongs to.
type Caller struct {
	Name string
	Role Role
}

// ErrUnknownKey says that a key isn't ours, or was withdrawn.
var ErrUnknownKey = errors.New("unknown key")

// rememberFor is how long a key counts as known for Remembered.
const rememberFor = time.Hour

// Keys checks and manages the keys.
type Keys struct {
	db    store.DBTX
	clock clock.Clock

	mu   sync.Mutex
	seen map[[sha256.Size]byte]sighting
}

type sighting struct {
	caller Caller
	at     time.Time
}

// NewKeys returns the keys of a database.
func NewKeys(db store.DBTX, clock clock.Clock) *Keys {
	return &Keys{db: db, clock: clock, seen: make(map[[sha256.Size]byte]sighting)}
}

// Caller returns whom a key belongs to, or ErrUnknownKey. It always asks the
// database, so a withdrawn key stops working at once.
func (k *Keys) Caller(ctx context.Context, key string) (Caller, error) {
	ctx, cancel := store.Limited(ctx)
	defer cancel()
	hash := sha256.Sum256([]byte(key))
	found, err := store.New(k.db).FindCredential(ctx, hash[:])
	if errors.Is(err, pgx.ErrNoRows) {
		k.forget(hash)
		return Caller{}, ErrUnknownKey
	}
	if err != nil {
		return Caller{}, fmt.Errorf("look up the key: %w", err)
	}
	caller := Caller{Name: found.Name, Role: Role(found.Role)}
	k.mu.Lock()
	defer k.mu.Unlock()
	k.seen[hash] = sighting{caller, k.clock.Now()}
	return caller, nil
}

// Remembered returns whom a key belonged to when it was last checked, if that
// was within the last hour. It is only for telling a trusted caller what is
// wrong while the database can't be asked.
func (k *Keys) Remembered(key string) (Caller, bool) {
	k.mu.Lock()
	defer k.mu.Unlock()
	last, ok := k.seen[sha256.Sum256([]byte(key))]
	if !ok || k.clock.Now().Sub(last.at) > rememberFor {
		return Caller{}, false
	}
	return last.caller, true
}

func (k *Keys) forget(hash [sha256.Size]byte) {
	k.mu.Lock()
	defer k.mu.Unlock()
	delete(k.seen, hash)
}

// New makes a key.
func New() string { return "jl_" + strings.ToLower(rand.Text()) }

// Add saves a key under a name, in place of the one it had.
func (k *Keys) Add(ctx context.Context, caller Caller, key string) error {
	hash := sha256.Sum256([]byte(key))
	err := store.New(k.db).SaveCredential(ctx, store.SaveCredentialParams{
		Name: caller.Name, Role: string(caller.Role), KeyHash: hash[:], CreatedAt: k.clock.Now(),
	})
	if err != nil {
		return fmt.Errorf("save the key: %w", err)
	}
	return nil
}

// Withdraw makes a caller's key useless, and says whether it had one.
func (k *Keys) Withdraw(ctx context.Context, caller Caller) (bool, error) {
	withdrawn, err := store.New(k.db).WithdrawCredential(ctx, store.WithdrawCredentialParams{
		Role: string(caller.Role), Name: caller.Name, WithdrawnAt: new(k.clock.Now()),
	})
	if err != nil {
		return false, fmt.Errorf("withdraw the key: %w", err)
	}
	return withdrawn > 0, nil
}
