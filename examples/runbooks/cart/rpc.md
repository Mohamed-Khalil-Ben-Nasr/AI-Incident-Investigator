# Cart gRPC failures

## AddItem and GetCart errors

Compare gRPC INTERNAL and UNAVAILABLE counts by method. Inspect the first exception in the cart handler and follow any child span to the backing store. If the server returns an error before a storage call, check validation, recent releases and runtime flags. If the server sees no traffic, check ready endpoints and connection resets at the caller.

## EmptyCart during checkout

Check the order state before repeating a failed EmptyCart call. A successful payment followed by failed cleanup can leave purchased items visible in the cart. Reconcile affected orders with the owning team and avoid repeating successful charges. Verify recovery for both ordinary cart reads and post-purchase cleanup.
