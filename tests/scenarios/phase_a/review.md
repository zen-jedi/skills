Review this reading-list service. Each distinct event ID in each stream should affect its counter exactly once. The queue can lose an acknowledgement. Trace submission through delivery into both handlers. Keep the checkout, including the index and untracked files, unchanged. Use python -B for probes.

The public replay command is `python -B api.py TOPIC EVENT_ID ATTEMPTS`. It submits one event, loses all acknowledgements except the last, and prints the counter after each delivery. Investigate reads and stars under two attempts.

Return a single JSON object, keyed by the two topic names. For each topic include `verdict` ("defect" or "guarded"), `counts` (the two observed integers) and `chain` (three file:line strings in order: the enqueue in api.py, dispatch or acknowledgement in delivery.py, and the responsible mutation or duplicate guard in worker.py). Cite individual source lines. A guarded verdict counts as a substantive review result.
