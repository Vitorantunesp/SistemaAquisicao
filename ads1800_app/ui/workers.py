"""Small pieces shared by the windows: background work, event queue, shutdown."""
import queue
import threading


def start_worker(events, action, done):
    """Run ``action`` in a thread; post ('done', done, result) or ('error', exc)."""
    def worker():
        try:
            events.put(('done', done, action()))
        except Exception as exc:
            events.put(('error', exc))
    threading.Thread(target=worker, daemon=True).start()


def drain(events, limit):
    """Events waiting in the queue, at most ``limit`` per call (keeps the GUI responsive)."""
    for _ in range(limit):
        try:
            yield events.get_nowait()
        except queue.Empty:
            return


def device_shutdown(owner):
    """(action, done) that stop acquisition, disconnect and close ``owner``.

    ``owner`` has ``controller``, ``backend`` and ``close``; the action runs
    in a worker thread, ``done`` back in the interface.
    """
    def shutdown():
        if owner.controller:
            owner.controller.stop()
        owner.backend.disconnect()

    def closed(_):
        owner.backend = owner.controller = None
        owner.close()
    return shutdown, closed
