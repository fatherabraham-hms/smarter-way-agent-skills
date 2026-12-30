---
name: agent-postgres
description: >-
  Start or stop a disposable local PostgreSQL database for an agent. Use when
  an agent needs a temporary Postgres instance for development, tests, or
  migrations without exposing it to remote callers.
---

# agent-postgres

Set `SKILL_DIR` to the directory containing this file. Run commands from the
project directory that will use the database.

## Start and connect

Capture the connection URL in `DATABASE_URL`:

```bash
export DATABASE_URL="$(python3 "$SKILL_DIR/bin/agent-postgres" up)"
```

Use the project's database client with `DATABASE_URL`. If `psql` is installed,
run SQL directly:

```bash
psql "$DATABASE_URL" <<'SQL'
CREATE TABLE agent_notes (id integer PRIMARY KEY, note text);
INSERT INTO agent_notes VALUES (1, 'first note');
SELECT * FROM agent_notes;
UPDATE agent_notes SET note = 'updated note' WHERE id = 1;
SQL
```

The database starts empty. Create the schema the project needs. The `agent` role
can create, query, and update tables.

To recover the URL in a later shell, run:

```bash
export DATABASE_URL="$(python3 "$SKILL_DIR/bin/agent-postgres" status)"
```

## Stop and discard data

Run this from the same project directory:

```bash
python3 "$SKILL_DIR/bin/agent-postgres" down
```

This removes the database and its data.

## Access boundary

The CLI publishes a random TCP port on `127.0.0.1` and uses a random password.
Remote callers cannot connect. The same OS user and container-engine
administrators can read the credential, so keep production and sensitive data
out of this database.
