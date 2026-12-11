# FastAPI backend

The backend and single worker share this application package. Compose starts
PostgreSQL and applies Alembic migrations before starting the runtime services.
Runtime database credentials have narrower permissions than the migration role.
Dependencies and hashes are in `requirements.lock`.

See [the local run guide](../START_HERE.md), [operational commands](../infra/README.md),
[the API contract](../specs/api.md), and [security acceptance](../specs/acceptance.md).
