# Checkout dependency timeouts

## Find the first missed deadline

A checkout deadline can expire in the API, in a dependency, or while waiting to start a call. Compare a slow PlaceOrder trace with a healthy trace for the same route. Follow the longest chain of blocking spans through shipping quotes, inventory reservations and payment authorization. Parallel child durations overlap. A fast child that returns CANCELLED at the parent deadline may be a bystander.

## Contain retry amplification

Compare logical orders with outbound request counts by trace and attempt. Repeated calls after a downstream timeout can exhaust the remaining request budget. Ask the owner to cap retries on safe reads and propagate the remaining deadline. Confirm that attempts per order and checkout p95 fall together. Reconcile any unknown charge outcome before retrying a payment.
