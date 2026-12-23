# Cart storage failures

## Slow Redis requests

Trace GetCart and AddItem to Redis. Compare command latency with time waiting for a client connection. Check whether cache misses, evictions or network resets coincide with cart failures. If Redis is healthy, inspect per-replica client connection reuse and serialization latency. Verify that the cart service actually uses the suspected endpoint before attributing faults to it.

## Missing cart contents

Separate an empty response from a failed read that the caller rendered as an empty cart. Check key expiry and the retention window. Compare successful writes with subsequent reads for the same anonymized cart identifier. Ask the owner to preserve failed writes for reconciliation. Avoid overwriting a known cart with an empty fallback after a read error.
