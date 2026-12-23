# Shipping quote dependency latency

## Carrier request timeout

Inspect GetQuote traces for time spent waiting on the carrier rate API. Compare shipping p95, HTTP client timeout counts and carrier latency by region and delivery method. Identify whether requests pile up before dispatch or wait for a response. A normal local handler and a slow carrier child span point to the network or the provider.

## Fallback rates

Check whether failed quotes trigger retries against the same carrier. Ask the shipping owner to reduce repeated attempts within a single checkout and consider an approved fallback rate if available. Validate quote accuracy and delivery estimates before resuming normal traffic. Confirm recovery in both carrier latency and successful quote counts.
