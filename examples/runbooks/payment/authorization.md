# Payment authorization latency

## Card processor timeout

Follow Charge spans into the external authorization provider. Compare provider response time, HTTP timeout counts and payment p99 with arrival rate. A connection timeout with no response and a read timeout after sending the charge have different recovery paths. Check if elevated latency is isolated to one provider or region. A long parent span alone does not identify the slow hop.

## Unknown charge outcome

An HTTP 504 or gRPC DEADLINE_EXCEEDED can arrive after the processor accepted the payment. Reconcile the order against the processor's status using the existing idempotency key. Ask the payments owner to pause automatic resubmissions if duplicates appear. Track pending authorizations and duplicate charges through recovery. Keep card details and full payment payloads out of incident reports.
