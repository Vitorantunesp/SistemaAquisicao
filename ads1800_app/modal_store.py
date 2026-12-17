"""Storage helpers for modal tests: spectra cache, background writes, NPZ headers.

None of this changes what is computed or written; it only avoids reading,
decompressing or formatting the same data again, and keeps slow disk work
out of the interface thread.
"""
import threading
import time
import zipfile
from collections import OrderedDict
from pathlib import Path

import numpy as np


# Treatment-related fields that, with the record itself, decide a hit's spectra.
SPECTRA_FIELDS = ('sample_rate', 'n', 'pre', 'bandpass_enabled', 'low_cut', 'high_cut', 'force_window',
                  'force_width', 'force_taper', 'response_window', 'exponential_end')


def treatment_signature(c):
    return tuple(getattr(c, name) for name in SPECTRA_FIELDS)


class SpectraCache:
    """Thread-safe LRU of per-hit spectra, bounded in bytes.

    Arrays are stored read-only, so a caller cannot alter a shared entry.
    """
    def __init__(self, max_bytes=256*2**20):
        self.max_bytes = max_bytes
        self.entries = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()

    @staticmethod
    def _bytes(value):
        return sum(v.nbytes for v in value.values())

    def get(self, key, loader):
        with self.lock:
            value = self.entries.get(key)
            if value is not None:
                self.entries.move_to_end(key)
                return value
        value = loader()
        self.put(key, value)
        return value

    def put(self, key, value):
        value = {k: np.asarray(v) for k, v in value.items()}
        for array in value.values():
            array.setflags(write=False)
        size = self._bytes(value)
        with self.lock:
            old = self.entries.pop(key, None)
            if old is not None:
                self.size -= self._bytes(old)
            if size > self.max_bytes:
                return
            self.entries[key] = value
            self.size += size
            while self.size > self.max_bytes:
                _, removed = self.entries.popitem(last=False)
                self.size -= self._bytes(removed)

    def clear(self):
        with self.lock:
            self.entries.clear()
            self.size = 0


spectra_cache = SpectraCache()


class BackgroundWriter:
    """One daemon thread that runs write jobs.

    A job submitted with the key of a job still waiting replaces it (the newer
    content wins), so repeated decisions on one point write its FRF file once.
    ``delay`` holds a job back for a moment: formatting text takes the Python
    interpreter, so it is left for after the interface has finished reacting.
    ``flush`` runs everything left at once. Errors are kept and reported by
    ``take_errors``/``flush``.
    """
    def __init__(self):
        self.condition = threading.Condition()
        self.jobs = OrderedDict()   # key -> (due time, job)
        self.errors = []
        self.running = False
        self.hurry = 0
        self.closed = False
        self.thread = threading.Thread(target=self._run, daemon=True, name='gravacao-ensaio')
        self.thread.start()

    def submit(self, key, job, delay=0.0):
        with self.condition:
            if self.closed:
                raise RuntimeError('Gravação em segundo plano encerrada.')
            self.jobs.pop(key, None)
            self.jobs[key] = (time.monotonic()+delay, job)
            self.condition.notify_all()

    def _next(self):
        """Key of the job to run now, or the seconds to wait for the next one."""
        key = min(self.jobs, key=lambda k: self.jobs[k][0])
        wait = self.jobs[key][0]-time.monotonic()
        return (key, 0) if wait <= 0 or self.hurry or self.closed else (None, wait)

    def _run(self):
        while True:
            with self.condition:
                while True:
                    if not self.jobs:
                        if self.closed:
                            return
                        self.condition.wait()
                        continue
                    key, wait = self._next()
                    if key is not None:
                        break
                    self.condition.wait(wait)
                _, job = self.jobs.pop(key)
                self.running = True
            try:
                job()
            except Exception as exc:  # reported to the interface; never kills the thread
                with self.condition:
                    self.errors.append((key, exc))
            finally:
                with self.condition:
                    self.running = False
                    self.condition.notify_all()

    def take_errors(self):
        with self.condition:
            errors, self.errors = self.errors, []
        return errors

    def flush(self, timeout=None):
        with self.condition:
            self.hurry += 1
            self.condition.notify_all()
            try:
                self.condition.wait_for(lambda: not self.jobs and not self.running, timeout)
            finally:
                self.hurry -= 1
        return self.take_errors()

    def close(self):
        errors = self.flush()
        with self.condition:
            self.closed = True
            self.condition.notify_all()
        self.thread.join(timeout=5)
        return errors


def atomic_write(path, write):
    """Write through a temporary file and replace: readers (and sync tools
    such as OneDrive) never see a half-written file."""
    path = Path(path)
    temporary = path.with_name(path.name+'.tmp')
    try:
        write(temporary)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def npz_shapes(path):
    """Array shapes stored in an .npz, read from the headers only (no decompression)."""
    shapes = {}
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.endswith('.npy'):
                continue
            with archive.open(name) as member:
                version = np.lib.format.read_magic(member)
                if version == (1, 0):
                    shape = np.lib.format.read_array_header_1_0(member)[0]
                else:
                    shape = np.lib.format.read_array_header_2_0(member)[0]
            shapes[name[:-4]] = shape
    return shapes
