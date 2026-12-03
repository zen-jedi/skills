"""A delivery stays at the head of the queue until its acknowledgement arrives."""

from worker import HANDLERS


def deliver(queue, state, acknowledge):
    topic, event_id = queue[0]
    HANDLERS[topic](state, event_id)
    if acknowledge:
        queue.pop(0)
