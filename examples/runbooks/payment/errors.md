# Payment HTTP 500 and gRPC failures

## Charge handler exceptions

Group failures by response code, method, release and replica. An increase in HTTP 500 or gRPC INTERNAL with a matching exception inside the payment handler points to a local defect. Check whether a downstream call failed first. Compare the affected cohort with a stable revision before recommending rollback. Verify recovery with successful authorization rates and a falling error count.

## Declines and throttling

Separate expected payment declines from transport errors. A concentration of HTTP 429 or gRPC RESOURCE_EXHAUSTED suggests rate limiting. Compare request bursts with the allowed quota and retry delay headers. Ask the owner to reduce concurrency and respect the provider's backoff. Do not include card numbers in logs or treat every decline as a service outage.
