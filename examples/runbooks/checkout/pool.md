# Checkout database connection pool saturation

## Acquisition timeout

Check pool utilization, pending borrowers and connection acquisition latency on each checkout replica. If active connections stay at the configured limit and order requests log a pool timeout before a SQL span starts, inspect how long the application holds connections. Healthy Postgres query times narrow the search toward the client. Compare checkout replicas to separate local exhaustion from a shared database limit.

## Connections held across network calls

Look for transactions left open during payment or shipping calls. Check idle in transaction age, database lock waits and pool release counts. Ask the owner to review missing cleanup paths and recent changes to transaction boundaries. Increasing every replica's pool can exhaust database capacity. Verify that pending borrowers drain while SQL latency and error rates remain stable.
