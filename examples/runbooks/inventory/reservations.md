# Inventory reservation failures

## Reservation conflicts

Separate genuine out-of-stock responses from availability errors. Compare stock levels with HTTP 409, gRPC ABORTED and failed ReserveItem spans by SKU. If failures cluster on one popular item, inspect concurrent reservations and transaction retries. A deployment affecting every item warrants checking the application handler and schema compatibility first.

## Database lock contention

Check whether reservation transactions spend most of their time waiting on row locks. Compare Postgres blocking sessions, statement durations and inventory connection pool waiters. Trace whether contested updates touch the same warehouse or item. Ask the owner to review transaction ordering and keep reservations short. Verify reserved quantities against successful orders after recovery.
