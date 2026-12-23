# Postgres connection capacity

## Too many clients

Check for SQLSTATE 53300, remaining connection slots reserved and rejected sessions. Compare active, idle and idle in transaction sessions with max_connections and the aggregate pool budget across services. A newly scaled deployment can multiply connection demand even if each replica is within its own limit. Identify which clients added sessions before the incident.

## Database lock waits

Inspect blocked queries and the transaction age of their blockers. A long-running transaction can keep borrowers busy and cause many client pool acquisition timeouts. Ask the database owner to review the oldest blocker and release strategy. Verify recovery by checking wait counts, new connections and completion times across affected clients.
