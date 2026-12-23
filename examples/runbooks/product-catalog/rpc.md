# Product catalog gRPC failures

## GetProduct and ListProducts errors

Group gRPC status codes by product identifier, method and server revision. A single SKU returning INTERNAL with a matching handler exception warrants checking that product's data. NOT_FOUND may reflect an expired listing. Test the hypothesis against a successful request for a different product on the same replica. Avoid equating missing data with downtime.

## Unavailable replicas

UNAVAILABLE, transport closing and connection refused can indicate missing ready endpoints. Compare client retries with server request counts and readiness changes. Check for restarts or a port mismatch after rollout. If affected clients never reached the server, investigate service routing before changing the handler. Confirm recovery on all replicas.
