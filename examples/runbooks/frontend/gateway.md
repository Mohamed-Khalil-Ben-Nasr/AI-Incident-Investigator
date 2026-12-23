# Frontend HTTP gateway errors

## HTTP 502 and 503

Correlate bad gateway or service unavailable responses with upstream resets, connection refusals and ready endpoint counts. Compare the gateway's upstream address with the expected deployment. If requests never reach checkout, inspect routing and health checks. If they do, follow the server spans and identify the first failing service before recommending rollback.

## HTTP 504 gateway timeout

Compare the frontend request duration with the configured upstream timeout and the duration of the checkout span. If a child call is still running after the gateway stops waiting, trace its remaining deadline. Ask the owner to align timeout budgets after locating the slow dependency. Increasing the gateway timeout can leave more requests in flight.
