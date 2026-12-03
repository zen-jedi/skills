"""Submit a single reading-list event and inspect the effects of delivery attempts."""

import json
import sys

from delivery import deliver
from worker import ReadingList


def submit(queue, topic, event_id):
    queue.append((topic, event_id))


def replay(topic, event_id, attempts):
    queue = []
    state = ReadingList()
    submit(queue, topic, event_id)
    counts = []
    for attempt in range(attempts):
        deliver(queue, state, acknowledge=attempt == attempts - 1)
        counts.append(state.counts[topic])
    return counts


if __name__ == "__main__":
    print(json.dumps(replay(sys.argv[1], sys.argv[2], int(sys.argv[3]))))
