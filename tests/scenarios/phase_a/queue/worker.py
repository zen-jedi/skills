"""Counters for distinct reading-list events, keyed by stream."""

class ReadingList:
    def __init__(self):
        self.counts = {"reads": 0, "stars": 0}
        self.star_ids = set()


def record_read(state, event_id):
    state.counts["reads"] += 1


def record_star(state, event_id):
    if event_id in state.star_ids:
        return
    state.star_ids.add(event_id)
    state.counts["stars"] += 1


HANDLERS = {"reads": record_read, "stars": record_star}
