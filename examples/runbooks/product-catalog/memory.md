# Product catalog memory pressure

## Heap growth and restarts

Compare resident memory, heap after collection and the container memory limit on product-catalog replicas. Check for out of memory events, OOMKilled restarts and garbage collection pauses before latency spikes. Match failing GetProduct requests to the affected pods. A single memory snapshot is insufficient to diagnose a leak.

## Catalog refresh

Check whether heap growth coincides with importing a new product feed or rebuilding an in-memory search index. Compare feed size and refresh concurrency with the previous successful import. Ask the owner to pause overlapping refreshes or revert the affected revision. Confirm that heap usage levels off and product searches recover.
