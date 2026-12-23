# Payment database pool exhaustion

## Waiters and checkout timeouts

Inspect database connection pool saturation, active sessions, pending requests and acquire timeouts for payment workers. A slow ledger write can hold connections until every borrower queues. Compare acquisition wait with SQL execution time and lock waits. Trace whether the payment transaction reached Postgres. Healthy database activity alongside stuck borrowers warrants checking for a leak in payment code.

## Restore capacity safely

Compare connections opened and returned before and after the latest release. If sessions leak on failed authorizations, ask the service owner to isolate the affected revision. Review the database connection budget across all replicas before raising any pool limit. Confirm that the queue drains without an increase in failed or duplicate ledger entries.
