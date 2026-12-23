# Cart process memory pressure

## OOMKilled workers

Compare working set bytes with the container limit on each cart worker. Check memory growth, garbage collection pauses, container restart count and the last termination reason. A sawtooth graph alone can be normal garbage collection. A rising baseline followed by OOMKilled and a reset supports container memory exhaustion. Check Redis memory separately.

## Large carts and retained objects

Compare response sizes, heap profiles and the distribution of line items per cart across revisions. Review cache retention and unbounded per-session maps. Recommend a bounded rollout of the last healthy revision if the change is isolated. Verify that memory stabilizes through several collection cycles and cart reads stop failing.
