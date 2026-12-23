# Redis memory saturation

## Eviction or rejected writes

Compare used_memory with maxmemory and inspect the eviction policy. A spike in evicted_keys and cache misses suggests displaced keys. OOM command not allowed with flat eviction counts can indicate rejected writes instead. Check command latency and affected key populations. Correlate the timing with cart read and write failures.

## Growing keyspace

Inspect key counts, expiration coverage and sampled value sizes by prefix. Look for a workload that stopped setting TTLs. Ask the storage owner to review retention policy and memory headroom before changing eviction settings. Avoid flushing shared data. Confirm that memory growth slows and write errors return to baseline.
