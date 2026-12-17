"""Per-sample trigger as it was before the vectorized ImpactCapture: reference for tests."""
import numpy as np
from collections import deque

class ReferenceCapture:
    """One explicitly armed hit; continuity and pretrigger survive block boundaries."""
    def __init__(self, config):
        config.validate()
        self.config = config
        self.history = deque(maxlen=config.pre)
        self.pending = None
        self.armed = False
        self.point = None
        self.last_time = None
        self.below = False
        self.quiet_armed = False
        self.quiet_history = deque(maxlen=max(2, round(config.quiet_duration*config.sample_rate)))
        self._quiet_revision = 0
        self._quiet_checked = -max(1, round(.02*config.sample_rate))
        self._quiet_cached = False

    def arm(self, point):
        if point not in [p[0] for p in self.config.points]:
            raise ValueError('Ponto desconhecido.')
        self.point = point
        self.pending = None
        self.armed = True
        self.below = False
        self.quiet_armed = False

    def cancel(self):
        self.armed = False
        self.pending = None

    @property
    def ready(self):
        waiting = self.armed and self.pending is None and self.below and len(self.history) == self.config.pre
        if waiting and self.config.rearm_noise_limits:
            f = self.history[-1][1]-self.config.trigger_offset
            if abs(f) < self.config.threshold*.01:
                # Refresh at display/status frequency, so the announced ready
                # state is current without scanning a long buffer per sample.
                self._quiet_checked = self._quiet_revision-max(1, round(.02*self.config.sample_rate))
                self.quiet_armed = self.response_quiet
        return bool(waiting and self.quiet_armed)

    @property
    def response_quiet(self):
        if not self.config.rearm_noise_limits:
            return True
        if len(self.quiet_history) < self.quiet_history.maxlen:
            return False
        # Remove local DC, but retain residual vibration when deciding to rearm.
        if self._quiet_revision-self._quiet_checked >= max(1, round(.02*self.config.sample_rate)):
            self._quiet_cached = bool(np.all(np.std(np.asarray(self.quiet_history), axis=0) <= self.config.rearm_noise_limits))
            self._quiet_checked = self._quiet_revision
        return self._quiet_cached

    def feed(self, times, force, acceleration):
        acceleration = np.asarray(acceleration)
        if acceleration.ndim == 1:
            acceleration = acceleration[:, None]
        if acceleration.shape != (len(times), len(self.config.sensors)):
            self.cancel()
            raise ValueError('Quantidade de acelerômetros incompatível com a configuração.')
        if not (len(times) == len(force) == len(acceleration)):
            self.cancel()
            raise ValueError('Bloco com tamanhos de canais diferentes.')
        result = None
        c = self.config
        for t, f, a in zip(times, force, acceleration):
            if not np.isfinite([t, f, *a]).all() or (self.last_time is not None and
                    not .5 / c.sample_rate < t-self.last_time < 1.5 / c.sample_rate):
                self.cancel()
                self.history.clear()
                self.quiet_history.clear()
                self._quiet_cached = False
                self._quiet_revision = 0
                self._quiet_checked = -max(1, round(.02*c.sample_rate))
                self.last_time = None
                raise ValueError('Descontinuidade ou amostras inválidas: batida cancelada; rearme.')
            self.last_time = t
            row = (t, f, *a)
            if self.pending is not None:
                self.pending.append(row)
                if len(self.pending) == c.n:
                    result = (self.point, np.asarray(self.pending))
                    self.cancel()
            elif self.armed and len(self.history) == c.pre:
                centered = f-c.trigger_offset
                level = abs(centered) if c.polarity == 'Absoluto' else centered if c.polarity == 'Positivo' else -centered
                if level < c.threshold * .5:
                    self.below = True
                    # Check quiet before the pulse rises, then retain readiness
                    # through the rising edge. Its own acceleration must not
                    # veto a higher (50%-of-peak) force trigger.
                    if level < c.threshold*.01:
                        self.quiet_armed = self.response_quiet
                if self.below and level >= c.threshold:
                    if self.quiet_armed:
                        self.pending = list(self.history) + [row]
                    self.below = False
                    self.quiet_armed = False
            self.history.append(row)
            self.quiet_history.append(a)
            self._quiet_revision += 1
        return result


