# Recommendation cache memory pressure

## Unbounded cache growth

Compare process memory and recommendation latency against cache size, hit ratio and insertion rate. A rising key count with few removals may indicate missing eviction or repeatedly caching unique responses. Inspect any cache policy changes. Correlate OOMKilled restarts and long garbage collection pauses with failing ListRecommendations spans.

## Isolate optional work

Check whether product pages block on recommendation calls or omit suggestions when the service is slow. If the cache is responsible, ask the owner to restore a bounded cache policy and review key expiry. Verify that memory stays below the worker limit across traffic peaks and that product page latency recovers.
