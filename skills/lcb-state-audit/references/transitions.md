# Tracing a lifecycle across handlers

Follow one operation from creation to cleanup. Record the owner or generation, the event, the guard, the write and the resulting state at each step. Use the same operation ID across files. A suspicious transition needs a reachable event order and a failing assertion before a fix.

| Check | Question to answer in the event chain |
| --- | --- |
| Impossible states | Can two flags describe mutually exclusive states, such as a closed session that still owns a live request? |
| Unchecked transitions | Which handler writes without checking the current phase or owner? Look for a check that already dominates the write, including in the caller. |
| Unhandled events | Where does a late success, rejection or cancellation go after the phase changes? Is ignoring it intentional? |
| Stuck states | Can an early return or exception leave a pending operation without a completion or cleanup path? |
| Event order | What changes if cancellation arrives before completion, or a callback runs twice? |
| Stale copies | Does a callback read a captured flag or handle after its owner has been replaced? |
| Lifecycle | Does every registration, retry and teardown pair with the correct release, including partial initialization? |
| Stored state | After a restart, can persisted state recreate an operation that already ended? |

For example, pause completion of operation A, cancel A, start B and then release A's callback. Assert that B remains the owner and its result is unchanged. Control order with a barrier or stub. Avoid sleeps. If an owner check already prevents the write, cite it under `Leave As-Is` and test the next unguarded transition.
