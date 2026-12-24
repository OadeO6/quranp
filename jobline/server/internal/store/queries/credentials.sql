-- name: FindCredential :one
SELECT * FROM credential WHERE key_hash = $1 AND withdrawn_at IS NULL;

-- name: SaveCredential :exec
-- Adding a name again replaces its key.
INSERT INTO credential (name, role, key_hash, created_at) VALUES ($1, $2, $3, $4)
ON CONFLICT (role, name) DO UPDATE SET
    key_hash = excluded.key_hash, created_at = excluded.created_at, withdrawn_at = NULL
WHERE credential.key_hash <> excluded.key_hash OR credential.withdrawn_at IS NOT NULL;

-- name: WithdrawCredential :execrows
UPDATE credential SET withdrawn_at = $3 WHERE role = $1 AND name = $2 AND withdrawn_at IS NULL;

-- name: ListCredentials :many
SELECT name, role, created_at, withdrawn_at FROM credential ORDER BY role, name;
