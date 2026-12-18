"""Start API jobs independently; drain before releasing the leader lock."""
import threading

class ParallelJobs:
    def __init__(self):
        self.active = set()
    def __enter__(self):
        return self
    def submit(self, fn, job):
        self.active = {thread for thread in self.active if thread.is_alive()}
        thread = threading.Thread(target=fn, args=(job,), daemon=True, name='api-image-job')
        thread.start()
        self.active.add(thread)
    def __exit__(self, *exc):
        for thread in self.active:
            thread.join()
