"""Roving-hammer acquisition and ensemble H1/H2/Hv accelerance (SI units)."""
from dataclasses import asdict, dataclass, field, replace
from collections import OrderedDict
from pathlib import Path
from datetime import datetime
import json
import threading
import math
import uuid
import zipfile

import numpy as np
from scipy.signal import butter, sosfilt
from scipy.signal.windows import tukey
from ads1800_app.monitor_signal import validate_bandpass
from ads1800_app.frf_phase import excitation_mask, reliable_bins, unwrap_deg
from ads1800_app.modal_store import (BackgroundWriter, atomic_write, npz_shapes, spectra_cache,
                                    treatment_signature)


FORCE_WINDOWS = ('Força', 'Tukey adaptativa', 'Retangular', 'Hann')
RESPONSE_WINDOWS = ('Exponencial', 'Retangular', 'Hann')


@dataclass
class ModalConfig:
    sample_rate: float = 2000
    bandpass_enabled: bool = True
    low_cut: float = 1
    high_cut: float = 500
    duration: float = 2
    pretrigger: float = .05
    threshold: float = 10
    polarity: str = 'Absoluto'
    double_hit_gap: float = .002
    force_window: str = 'Força'
    response_window: str = 'Exponencial'
    force_width: float = .03
    force_taper: float = .25  # Tukey adaptativa: alpha (fração do contato em transição cosseno)
    exponential_end: float = .01
    force_channel: int = 0
    response_channel: int = 1
    force_factor: float = 1
    response_factor: float = 1
    force_limits: tuple | None = None
    response_limits: tuple | None = None
    averages: int = 3
    outline: list = field(default_factory=lambda: [[0, 0], [1, 0], [1, .5], [0, .5]])
    points: list = field(default_factory=lambda: [['P1', .1, .25], ['P2', .5, .25], ['P3', .9, .25]])
    accelerometer: list = field(default_factory=lambda: [.5, .25])
    additional_accelerometers: list = field(default_factory=list)
    ambient_temperature_c: float | None = None
    analysis_band: tuple | None = None
    trigger_offset: float = 0
    rearm_noise_limits: tuple = ()
    quiet_duration: float = .2

    @property
    def sensors(self):
        return [dict(name='A1', channel=self.response_channel, position=self.accelerometer,
                     factor=self.response_factor, limits=self.response_limits), *self.additional_accelerometers]

    def for_sensor(self, index):
        sensor = self.sensors[index]
        return replace(self, response_channel=sensor['channel'], accelerometer=sensor['position'],
                       response_factor=sensor['factor'], response_limits=sensor.get('limits'), additional_accelerometers=[],
                       rearm_noise_limits=(self.rearm_noise_limits[index],) if self.rearm_noise_limits else ())

    @property
    def n(self):
        return round(self.duration * self.sample_rate)

    @property
    def pre(self):
        return round(self.pretrigger * self.sample_rate)

    def validate(self):
        if not math.isfinite(self.trigger_offset) or not math.isfinite(self.quiet_duration) or not .01 <= self.quiet_duration <= 10:
            raise ValueError('Linha de base do trigger ou tempo de repouso inválido.')
        if self.analysis_band is not None and (len(self.analysis_band) != 2 or
                not all(math.isfinite(v) for v in self.analysis_band) or
                not 0 < self.analysis_band[0] < self.analysis_band[1] < self.sample_rate/2):
            raise ValueError('Banda de análise deve ser positiva e inferior a Nyquist.')
        if self.rearm_noise_limits and (len(self.rearm_noise_limits) != len(self.sensors) or
                not all(math.isfinite(v) and v > 0 for v in self.rearm_noise_limits)):
            raise ValueError('Limites de repouso devem corresponder aos acelerômetros.')
        if self.ambient_temperature_c is not None and (not math.isfinite(self.ambient_temperature_c) or self.ambient_temperature_c < -273.15):
            raise ValueError('Temperatura ambiente deve ser finita, em °C, e não inferior ao zero absoluto.')
        numbers = [self.sample_rate, self.duration, self.pretrigger, self.threshold,
                   self.force_width, self.exponential_end, self.force_factor, self.response_factor, self.double_hit_gap]
        if not all(math.isfinite(x) for x in numbers):
            raise ValueError('Parâmetros devem ser finitos.')
        if self.sample_rate <= 0 or not 16 <= self.n <= 2_000_000:
            raise ValueError('O registro deve ter entre 16 e 2 milhões de amostras.')
        if not 0 < self.double_hit_gap < self.duration:
            raise ValueError('Intervalo de separação de contatos deve ser positivo e menor que o registro.')
        if self.bandpass_enabled:
            validate_bandpass(self.sample_rate, self.low_cut, self.high_cut)
        if not 2 <= self.pre < self.n - 4 or self.threshold <= 0:
            raise ValueError('Use pré-trigger de pelo menos 2 amostras, menor que o registro, e trigger positivo.')
        if not 1 / self.sample_rate <= self.force_width < (self.n-self.pre) / self.sample_rate:
            raise ValueError('Duração da janela de força deve caber no pós-trigger.')
        if not 0 < self.exponential_end <= 1 or self.averages < 2:
            raise ValueError('Resíduo exponencial deve estar em (0, 1]; use pelo menos 2 médias.')
        if self.response_window == 'Exponencial' and -np.log(self.exponential_end)*self.pre/(self.n-self.pre-1) > 20:
            raise ValueError('Exponencial amplifica demais o pré-trigger. Reduza o pré-trigger ou use uma exponencial mais suave.')
        if self.force_channel == self.response_channel or min(self.force_channel, self.response_channel) < 0:
            raise ValueError('Selecione canais distintos para força e aceleração.')
        if self.force_factor == 0 or self.response_factor == 0:
            raise ValueError('Fatores de conversão não podem ser zero.')
        if not 0 <= self.force_taper <= 1:
            raise ValueError('O parâmetro alfa da janela Tukey deve estar entre 0 e 1.')
        if self.force_window not in FORCE_WINDOWS or self.response_window not in ('Exponencial', 'Retangular', 'Hann'):
            raise ValueError('Janela desconhecida.')
        if self.polarity not in ('Absoluto', 'Positivo', 'Negativo'):
            raise ValueError('Polaridade desconhecida.')
        if len(self.outline) < 3 or not self.points or len(self.accelerometer) != 2:
            raise ValueError('Informe contorno com 3 vértices, pontos de impacto e acelerômetro XY.')
        ids = [str(p[0]).strip() for p in self.points]
        if any(not x for x in ids) or len(set(ids)) != len(ids):
            raise ValueError('Identificadores dos pontos devem ser preenchidos e únicos.')
        xy = [*self.outline, *[p[1:] for p in self.points], self.accelerometer]
        if any(len(p) != 2 or not all(math.isfinite(float(v)) for v in p) for p in xy):
            raise ValueError('Coordenadas XY devem ser finitas.')
        outline = np.asarray(self.outline, float)
        area = np.sum(outline[:, 0]*np.roll(outline[:, 1], -1)-outline[:, 1]*np.roll(outline[:, 0], -1))
        if abs(area) < 1e-12:
            raise ValueError('Contorno deve ter área diferente de zero, com vértices em ordem.')
        for limits in (self.force_limits, self.response_limits):
            if limits is not None and (len(limits) != 2 or not all(math.isfinite(v) for v in limits) or limits[0] >= limits[1]):
                raise ValueError('Limites de engenharia inválidos.')
        channels, names = {self.force_channel, self.response_channel}, {'A1'}
        for sensor in self.additional_accelerometers:
            try:
                name, channel = sensor['name'], sensor['channel']
                if not isinstance(name, str) or not name.strip() or name != name.strip() or name in names or any(v in name for v in ';\r\n'):
                    raise ValueError('Nomes dos acelerômetros devem ser únicos; A1 é reservado ao primeiro.')
                if not isinstance(channel, int) or channel < 0 or channel in channels:
                    raise ValueError('Cada acelerômetro e martelo deve usar um canal distinto.')
                self.for_sensor(len(names)).validate()
                names.add(name)
                channels.add(channel)
            except (KeyError, TypeError, IndexError) as exc:
                raise ValueError('Configuração de acelerômetro adicional inválida.') from exc

    @classmethod
    def from_dict(cls, values):
        # Old captures predate filtering: preserve the meaning of their saved FRFs.
        return cls(**dict({'bandpass_enabled': False}, **values))


def processed_signals(c, force, acceleration):
    """SI baseline removal then identical causal SOS filters, before any windows."""
    values = np.asarray([force, acceleration], dtype=float).copy()
    if values.shape != (2, c.n) or not np.isfinite(values).all():
        raise ValueError('Registro incompleto ou inválido.')
    values -= values[:, :max(1, c.pre//2)].mean(axis=1, keepdims=True)
    if c.bandpass_enabled:
        validate_bandpass(c.sample_rate, c.low_cut, c.high_cut)
        sos = butter(4, [c.low_cut, c.high_cut], btype='bandpass', fs=c.sample_rate, output='sos')
        values = sosfilt(sos, values, axis=1)
    return values


class ImpactCapture:
    """One explicitly armed hit; continuity and pretrigger survive block boundaries.

    Blocks are processed with array operations: the per-sample decisions of the
    trigger (arming below 50% of the threshold, rest check of the responses
    below 1% of it, crossing the threshold) are located with vectorized masks
    and only the few events in a block are handled one by one. The result is
    the same as testing sample by sample.
    """
    def __init__(self, config):
        config.validate()
        self.config = config
        self.columns = 2+len(config.sensors)
        self._history = np.empty((0, self.columns))
        self._buffer = None
        self._count = 0
        self.armed = False
        self.point = None
        self.last_time = None
        self.below = False
        self.quiet_armed = False
        self.quiet_length = max(2, round(config.quiet_duration*config.sample_rate))
        self._quiet = np.empty((0, len(config.sensors)))
        self._quiet_step = max(1, round(.02*config.sample_rate))
        self._quiet_revision = 0
        self._quiet_checked = -self._quiet_step
        self._quiet_cached = False

    @property
    def pending(self):
        """Samples of the capture in progress (pretrigger + after), or None."""
        return None if self._buffer is None else self._buffer[:self._count]

    @property
    def history(self):
        """Last pretrigger samples (rows t, force, accelerations...)."""
        return self._history

    def arm(self, point):
        if point not in [p[0] for p in self.config.points]:
            raise ValueError('Ponto desconhecido.')
        self.point = point
        self._buffer = None
        self.armed = True
        self.below = False
        self.quiet_armed = False

    def cancel(self):
        self.armed = False
        self._buffer = None

    @property
    def ready(self):
        waiting = self.armed and self._buffer is None and self.below and len(self._history) == self.config.pre
        if waiting and self.config.rearm_noise_limits:
            f = self._history[-1, 1]-self.config.trigger_offset
            if abs(f) < self.config.threshold*.01:
                # Refresh at display/status frequency, so the announced ready
                # state is current without scanning a long buffer per sample.
                self._quiet_checked = self._quiet_revision-self._quiet_step
                self.quiet_armed = self.response_quiet
        return bool(waiting and self.quiet_armed)

    @property
    def response_quiet(self):
        if not self.config.rearm_noise_limits:
            return True
        if len(self._quiet) < self.quiet_length:
            return False
        # Remove local DC, but retain residual vibration when deciding to rearm.
        if self._quiet_revision-self._quiet_checked >= self._quiet_step:
            self._quiet_cached = self._is_quiet(self._quiet)
            self._quiet_checked = self._quiet_revision
        return self._quiet_cached

    def _is_quiet(self, window):
        return bool(np.all(np.std(window, axis=0) <= self.config.rearm_noise_limits))

    @staticmethod
    def _tail(values, count):
        return values[max(0, len(values)-count):] if count > 0 else values[:0]

    def _append(self, rows):
        """Pretrigger and rest histories follow every sample, as before."""
        if len(rows):
            self._history = self._tail(np.concatenate([self._history, rows]), self.config.pre)
            self._quiet = self._tail(np.concatenate([self._quiet, rows[:, 2:]]), self.quiet_length)
            self._quiet_revision += len(rows)

    def _quiet_at(self, rows, positions):
        """``response_quiet`` evaluated, in order, before each of ``positions``
        (indices in ``rows``), with its cache. Returns the last value."""
        if not self.config.rearm_noise_limits:
            return True
        start_length, start_revision = len(self._quiet), self._quiet_revision
        # The rest buffer is full from this index on (it only grows here).
        full_from = max(0, self.quiet_length-start_length)
        value = False
        index = np.searchsorted(positions, full_from)
        while index < len(positions):
            # Next evaluation that refreshes the cache: full and a step since the last.
            first = max(full_from, self._quiet_checked+self._quiet_step-start_revision)
            index = max(index, np.searchsorted(positions, first))
            if index >= len(positions):
                break
            j = int(positions[index])
            window = self._tail(np.concatenate([self._quiet, rows[:j, 2:]]), self.quiet_length)
            self._quiet_cached = self._is_quiet(window)
            self._quiet_checked = start_revision+j
            index += 1
        if len(positions):
            value = self._quiet_cached if positions[-1] >= full_from else False
        return value

    def _armed_scan(self, rows):
        """Armed, pretrigger full, no capture yet. Returns the index of the
        sample that starts a capture, or None; state follows the samples before it."""
        c = self.config
        while len(rows):
            centered = rows[:, 1]-c.trigger_offset
            level = abs(centered) if c.polarity == 'Absoluto' else centered if c.polarity == 'Positivo' else -centered
            low = level < c.threshold*.5
            below_before = self.below | ((np.cumsum(low)-low) > 0)
            events = np.flatnonzero((level >= c.threshold) & below_before)
            end = int(events[0]) if len(events) else len(rows)
            quiet = np.flatnonzero(level[:end] < c.threshold*.01)
            if len(quiet):
                self.quiet_armed = self._quiet_at(rows, quiet)
            self.below = bool(self.below or low[:end].any())
            if not len(events):
                self._append(rows)
                return None
            self._append(rows[:end])
            if self.quiet_armed:
                return end
            # Crossing while the responses were not at rest: wait for a new arming.
            self.below = False
            self.quiet_armed = False
            self._append(rows[end:end+1])
            rows = rows[end+1:]
            self._offset += end+1
        return None

    def _process(self, rows):
        c = self.config
        result = None
        position = 0
        while position < len(rows):
            rest = rows[position:]
            if self._buffer is not None:
                take = min(c.n-self._count, len(rest))
                self._buffer[self._count:self._count+take] = rest[:take]
                self._count += take
                self._append(rest[:take])
                position += take
                if self._count == c.n:
                    result = (self.point, self._buffer)
                    self.cancel()
            elif not self.armed:
                self._append(rest)
                position = len(rows)
            elif len(self._history) < c.pre:
                take = min(c.pre-len(self._history), len(rest))
                self._append(rest[:take])
                position += take
            else:
                self._offset = 0
                start = self._armed_scan(rest)
                if start is None:
                    position = len(rows)
                    continue
                start += self._offset
                self._buffer = np.empty((c.n, self.columns))
                self._buffer[:c.pre] = self._history
                self._buffer[c.pre] = rest[start]
                self._count = c.pre+1
                self.below = False
                self.quiet_armed = False
                self._append(rest[start:start+1])
                position += start+1
                if self._count == c.n:
                    result = (self.point, self._buffer)
                    self.cancel()
        return result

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
        c = self.config
        if not len(times):
            return None
        rows = np.column_stack([np.asarray(times, float), np.asarray(force, float), np.asarray(acceleration, float)])
        bad = ~np.isfinite(rows).all(axis=1)
        steps = np.diff(rows[:, 0], prepend=np.nan if self.last_time is None else self.last_time)
        with np.errstate(invalid='ignore'):
            continuity = (steps > .5/c.sample_rate) & (steps < 1.5/c.sample_rate)
        if self.last_time is None:
            continuity[0] = True
        bad |= ~continuity
        first_bad = int(np.argmax(bad)) if bad.any() else len(rows)
        result = self._process(rows[:first_bad])
        if first_bad < len(rows):
            self.cancel()
            self._history = self._history[:0]
            self._quiet = self._quiet[:0]
            self._quiet_cached = False
            self._quiet_revision = 0
            self._quiet_checked = -self._quiet_step
            self.last_time = None
            raise ValueError('Descontinuidade ou amostras inválidas: batida cancelada; rearme.')
        self.last_time = float(rows[-1, 0])
        return result


def contact_window(c, force):
    """Adaptive Tukey force window from the zero crossings around the main pulse.

    A boundary is the first sample, walking out from the peak, at or below the
    noise floor (zero crossing, or return to noise when there is no crossing).

    ``force`` is the original record (SI, unfiltered). Only its pretrigger
    baseline is removed, so the detected contact does not depend on the
    software band-pass. Weight 1 between the crossings that enclose the
    peak, shaped as a Tukey window whose zeros fall on those crossings
    (``force_taper`` = alpha: 0 rectangular, 1 Hann), zero elsewhere. The
    hammer's opposite-sign ringing (tip mass after separation) and the
    lobes around the pulse are removed.
    The search is bounded by ``force_width`` after the trigger.
    """
    f = np.asarray(force, float)
    if f.shape != (c.n,) or not np.isfinite(f).all():
        raise ValueError('Registro de força inválido para a janela adaptativa.')
    f = f-np.mean(f[:max(1, c.pre//2)])
    lo = max(1, c.pre//2)
    hi = min(c.n, c.pre+max(2, round(c.force_width*c.sample_rate))+1)
    start = max(lo, c.pre-2)
    peak = start+int(np.argmax(abs(f[start:hi])))
    sign = 1. if f[peak] >= 0 else -1.
    level = sign*f
    # "Zero" is the noise floor: a slightly positive baseline must not stretch
    # the contact across the pretrigger. 3 sigma of the early pretrigger, at
    # least 0.5% of the peak.
    floor = max(3*float(np.std(f[:max(2, c.pre//2)])), .005*float(level[peak]))
    left = right = peak
    while left > lo and level[left-1] > floor:
        left -= 1
    while right < hi-1 and level[right+1] > floor:
        right += 1
    closed = right < hi-1 or level[min(right+1, c.n-1)] <= floor
    width = right-left+1
    # Tukey over [crossing before, crossing after]: the crossing samples get
    # weight 0, so no opposite-sign force survives; force_taper is alpha.
    a, b = left-1, min(c.n, right+2)
    window = np.zeros(c.n)
    window[a:b] = tukey(right-left+3, c.force_taper)[:b-a]
    info = {'start': int(left), 'end': int(right), 'peak': int(peak),
            'contact_ms': float(width/c.sample_rate*1000),
            'start_s': float((left-c.pre)/c.sample_rate), 'end_s': float((right-c.pre)/c.sample_rate),
            'closed': bool(closed)}
    return window, info


def windows(c, force=None):
    """Force and response windows. The adaptive Tukey needs the hit's
    original force record; without it a nominal pulse window (trigger to
    ``force_width``) stands in, e.g. for noise-power estimates."""
    force_record = force
    force = np.ones(c.n)
    response = np.ones(c.n)
    if c.force_window == 'Tukey adaptativa':
        if force_record is not None:
            force = contact_window(c, force_record)[0]
        else:
            force[:max(0, c.pre-2)] = 0
            force[min(c.n, c.pre+round(c.force_width*c.sample_rate)):] = 0
    elif c.force_window == 'Hann':
        force = np.hanning(c.n)
    elif c.force_window == 'Força':
        # Keep the pulse onset preceding the threshold, then taper the last 20%.
        end = min(c.n, c.pre + round(c.force_width*c.sample_rate))
        taper = max(1, round((end-c.pre)*.2))
        force[end:] = 0
        force[end-taper:end] = .5*(1+np.cos(np.linspace(0, np.pi, taper)))
    if c.response_window == 'Hann':
        response = np.hanning(c.n)
    elif c.response_window == 'Exponencial':
        # A common exponential preserves the shifted transfer function H(alpha+iw).
        # Anchor it at the trigger, including its continuation in the pretrigger.
        response = np.exp(-exponential_alpha(c)*(np.arange(c.n)-c.pre)/c.sample_rate)
        force *= response
    return force, response


def exponential_alpha(c):
    if c.response_window != 'Exponencial':
        return 0.0
    return float(-np.log(c.exponential_end)/((c.n-c.pre-1)/c.sample_rate))


def hit_spectra(c, force, acceleration):
    f, a = processed_signals(c, force, acceleration)
    wf, wa = windows(c, force)
    return np.fft.rfft(f*wf), np.fft.rfft(a*wa), f*wf, a*wa


def detect_contacts(force, fs, gap, noise=0.0, *, min_peak=.1, min_impulse=.05):
    """Hammer contacts in a baseline-removed force record.

    A contact starts above 10% of the peak and ends below 3% (hysteresis), so
    noise around one level does not split a pulse. Pulses separated by less
    than ``gap`` are one contact (tip chatter). A further contact must reach
    ``min_peak`` of the main peak and ``min_impulse`` of its impulse (area):
    narrow ringing or opposite-polarity undershoot is not a new contact,
    while a weaker but real second hit, even a slow one, is reported.
    """
    f = np.asarray(force, float)
    if not len(f):
        return []
    sign = 1 if f[np.argmax(abs(f))] >= 0 else -1
    level = sign*f
    peak = float(np.max(level))
    if peak <= 0:
        return []
    start_level = max(.1*peak, 8*noise, 1e-12)
    end_level = max(.03*peak, 4*noise, 1e-12)
    pulses, start = [], None
    for i, value in enumerate(level):
        if start is None and value >= start_level:
            start = i
            # Include the rising edge that precedes the start level.
            while start > 0 and level[start-1] > end_level:
                start -= 1
        elif start is not None and value < end_level:
            pulses.append([start, i])
            start = None
    if start is not None:
        pulses.append([start, len(level)])
    gap_samples = max(1, math.ceil(gap*fs))
    merged = []
    for pulse in pulses:
        if merged and pulse[0]-merged[-1][1] < gap_samples:
            merged[-1][1] = pulse[1]
        else:
            merged.append(pulse)
    contacts = [dict(start=a, end=b, peak=float(np.max(level[a:b])),
                     impulse=float(np.sum(np.clip(level[a:b], 0, None)))/fs) for a, b in merged]
    if not contacts:
        return []
    main = max(contacts, key=lambda p: p['peak'])
    return [p for p in contacts if p is main or
            (p['peak'] >= min_peak*main['peak'] and p['impulse'] >= min_impulse*main['impulse'])]


def analyze_hit(c, data):
    if data.shape != (c.n, 3) or not np.isfinite(data).all():
        raise ValueError('Registro incompleto ou inválido.')
    # Use early pretrigger only so the rising pulse does not bias the baseline.
    baseline = max(1, c.pre//2)
    f = data[:, 1] - np.mean(data[:baseline, 1])
    a = data[:, 2] - np.mean(data[:baseline, 2])
    F, A, windowed_f, windowed_a = hit_spectra(c, data[:, 1], data[:, 2])
    issues = []
    peak = float(np.max(abs(f)))
    noise = float(np.std(f[:baseline]))
    contacts = detect_contacts(f, c.sample_rate, c.double_hit_gap, noise)
    if len(contacts) > 1:
        main = max(contacts, key=lambda p: p['peak'])
        other = max((p for p in contacts if p is not main), key=lambda p: p['peak'])
        delay = abs(other['start']-main['start'])/c.sample_rate*1000
        issues.append(f'Possível impacto duplo ({len(contacts)} contatos; outro contato a {delay:.1f} ms '
                      f'com {other["peak"]/max(main["peak"], 1e-30):.0%} do pico; separação mínima '
                      f'{c.double_hit_gap*1000:g} ms)')
    snr = float(20*np.log10(max(peak, 1e-30)/max(noise, 1e-15)))
    if snr < 20:
        issues.append('Força com baixo sinal/ruído (<20 dB)')
    for label, signal, limits in [('Força', data[:, 1], c.force_limits), ('Aceleração', data[:, 2], c.response_limits)]:
        if limits is not None:
            low, high = limits
            margin = .001*(high-low)
            near_low, near_high = signal <= low+margin, signal >= high-margin
            repeated = np.any(near_low[1:] & near_low[:-1]) or np.any(near_high[1:] & near_high[:-1])
            if np.any(signal <= low) or np.any(signal >= high) or repeated:
                issues.append(f'{label}: possível saturação (limite atingido ou amostras consecutivas a 0,1% da faixa)')
            elif np.any(near_low | near_high):
                issues.append(f'{label}: pico isolado próximo ao limite; conferir sinal')
    tail = np.sqrt(np.mean(a[-max(2, c.n//10):]**2))
    rms = np.sqrt(np.mean(a[c.pre:]**2))
    decay = float(tail/max(rms, 1e-30))
    if decay > .2:
        issues.append('Resposta não decaiu (RMS final >20% do RMS pós-trigger)')
    if c.force_window == 'Força':
        end = c.pre + round(c.force_width*c.sample_rate)
        if np.max(abs(f[max(c.pre, end-2):])) > .05*max(peak, 1e-30):
            issues.append('Força fora da janela (>5% do pico)')
    contact = None
    if c.force_window == 'Tukey adaptativa':
        _, contact = contact_window(c, data[:, 1])
        if not contact['closed']:
            issues.append('Força não cruzou zero dentro da janela de busca; aumente a duração da janela de força')
        elif contact['end']-contact['start']+1 < 3:
            issues.append(f"Contato com {contact['end']-contact['start']+1} amostra(s): janela Tukey pouco resolvida; "
                          'aumente a taxa de amostragem ou use ponteira mais macia')
    return {'F': F, 'A': A, 'force': windowed_f, 'acceleration': windowed_a,
            'peak_N': peak, 'snr_dB': snr, 'tail_ratio': decay, 'issues': issues, 'contact': contact}


def acceleration_psd(c, spectrum):
    """One-sided window-energy normalized periodogram, (m/s²)²/Hz."""
    _, window = windows(c)
    density = abs(np.asarray(spectrum))**2/(c.sample_rate*np.sum(window**2))
    density[1:-1 if c.n % 2 == 0 else None] *= 2
    return density


def spectral_densities(c, hits):
    """One-sided densities of the windowed records, per Hz (no window gain correction).

    The common 1/(fs*N) scale cancels in H1 and coherence, including when
    force and response have different acquisition windows.
    """
    F = np.asarray([h['F'] for h in hits])
    A = np.asarray([h['A'] for h in hits])
    scale = np.full(c.n//2+1, 1/(c.sample_rate*c.n))
    scale[1:-1 if c.n % 2 == 0 else None] *= 2
    return (np.mean(abs(F)**2, axis=0)*scale,
            np.mean(abs(A)**2, axis=0)*scale,
            np.mean(A*np.conj(F), axis=0)*scale)


ESTIMATORS = ('H1', 'H2', 'Hv')


def frf_estimates(c, hits, estimators=ESTIMATORS):
    """Several estimators from one pass over the hits (see ``ensemble``).

    Returns ``freq, {estimator: H}, coherence, Sff``; the spectral densities
    are computed once and shared, so H1, H2 and Hv cost about one estimate.
    """
    if any(e not in ESTIMATORS for e in estimators):
        raise ValueError('Estimador da FRF deve ser H1, H2 ou Hv.')
    freq = np.fft.rfftfreq(c.n, 1/c.sample_rate)
    if not hits:
        return (freq, {e: np.full(len(freq), np.nan, complex) for e in estimators},
                np.full(len(freq), np.nan), None)
    ff, aa, af = spectral_densities(c, hits)
    valid = (ff > max(float(ff.max())*1e-10, 1e-30)) & (aa > 1e-30)
    if c.bandpass_enabled:
        valid &= (freq >= c.low_cut) & (freq <= c.high_cut)
    if c.analysis_band is not None:
        valid &= (freq >= c.analysis_band[0]) & (freq <= c.analysis_band[1])
    cross = valid & (abs(af) > 1e-30)
    result = {}
    for estimator in estimators:
        h = np.full(len(freq), np.nan, complex)
        if estimator == 'H2':
            h[cross] = aa[cross]/np.conj(af[cross])
        elif estimator == 'Hv':
            h[cross] = np.sqrt(aa[cross]/ff[cross])*af[cross]/abs(af[cross])
        else:
            h[valid] = af[valid]/ff[valid]
        result[estimator] = h
    coherence = np.full(len(freq), np.nan)
    if len(hits) >= 2:
        # As before, coherence follows the bins valid for the main estimator.
        mask = valid if estimators[0] == 'H1' else cross
        coherence[mask] = np.clip(abs(af[mask])**2/(ff[mask]*aa[mask]), 0, 1)
    return freq, result, coherence, ff


def ensemble(c, hits, estimator='H1'):
    """Averaged accelerance and ordinary coherence of the hits.

    H1 = Sfa/Sff minimizes noise on the response (usual for impact tests:
    unbiased by response noise, biased low by force noise). H2 = Saa/Saf
    minimizes noise on the force (biased high by response noise, better
    at resonances when the force is clean). |H1|/|H2| equals the coherence;
    with one hit they are identical. Hv is the total-least-squares estimate
    (noise on force and response); for one input it is the geometric mean:
    |Hv| = sqrt(|H1|·|H2|) = sqrt(Saa/Sff), with the common phase of H1/H2
    (Hv = H1/γ).
    """
    if estimator not in ESTIMATORS:
        raise ValueError('Estimador da FRF deve ser H1, H2 ou Hv.')
    freq, result, coherence, _ = frf_estimates(c, hits, (estimator,))
    return freq, result[estimator], coherence


def reliable_phase_bins(c, hits, h1, coherence, force_density=None):
    """Bins where the H1 phase is meaningful: excited by the hammer and coherent.

    Only display and the unwrapped column use this; H1 itself is unchanged.
    ``force_density`` (Sff from ``frf_estimates``) avoids recomputing it.
    """
    if not hits:
        return np.zeros(len(h1), bool)
    force = spectral_densities(c, hits)[0] if force_density is None else force_density
    return reliable_bins(h1, coherence, excitation=excitation_mask(force, valid=np.isfinite(h1)))


STATUSES = ('pendente', 'aceita', 'rejeitada', 'desabilitada')
# Signal treatment applied to saved raw records; editable during a test.
PROCESSING_KEYS = ('bandpass_enabled', 'low_cut', 'high_cut', 'force_window', 'force_width', 'force_taper',
                   'response_window', 'exponential_end', 'averages')
TREATMENT_KEYS = PROCESSING_KEYS[:-1]


class ModalSession:
    """Immutable configuration per run; every capture persisted before review."""
    def __init__(self, directory, config, acquisition_metadata=None):
        config.validate()
        self.config = ModalConfig(**json.loads(json.dumps(asdict(config))))
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        self.records = []
        self.metadata = dict(acquisition_metadata or {})
        self.metadata.setdefault('session_created_at', datetime.now().astimezone().isoformat(timespec='seconds'))
        self._init_storage()
        self.save_manifest()

    def _init_storage(self):
        self.writer = None      # None: writes happen immediately (scripts, tests)
        self._unsaved = {}      # capture file -> arrays still being written
        self._recent = OrderedDict()  # last captures read from disk
        self._recent_lock = threading.Lock()
        self.load_warnings = []

    def start_background_writes(self):
        """Interface mode: compress captures and write FRF files off the GUI thread."""
        if self.writer is None:
            self.writer = BackgroundWriter()

    def take_write_errors(self):
        return [] if self.writer is None else self.writer.take_errors()

    def flush(self):
        """Wait for pending writes; raise if any failed."""
        if self.writer is None:
            return
        errors = self.writer.flush()
        if errors:
            raise OSError('Falha ao gravar arquivos do ensaio: ' + '; '.join(str(e) for _, e in errors))

    def close(self):
        """Finish pending writes and stop the writer thread."""
        if self.writer is None:
            return []
        writer, self.writer = self.writer, None
        return writer.close()

    @classmethod
    def load(cls, directory):
        directory = Path(directory).resolve()
        payload = json.loads((directory/'session.json').read_text(encoding='utf-8'))
        if payload.get('schema') not in (1, 2):
            raise ValueError('Versão de ensaio não suportada.')
        config = ModalConfig.from_dict(payload['config'])
        config.validate()
        records, missing = [], []
        sensors = len(config.sensors)
        expected = {'time': (config.n,), 'force_N': (config.n,), 'acceleration_m_s2': (config.n,),
                    'F': (config.n//2+1,), 'A': (config.n//2+1,)}
        if sensors > 1:
            expected.update(accelerations_m_s2=(config.n, sensors), responses_A=(sensors, config.n//2+1))
        points = {p[0] for p in config.points}
        for record in payload['records']:
            path = (directory/record['file']).resolve()
            if path.parent != directory or path.suffix != '.npz':
                raise ValueError('Caminho de captura inválido.')
            if record['point'] not in points or record['status'] not in STATUSES:
                raise ValueError('Registro de captura inválido.')
            if not path.exists():
                # E.g. the program closed while the capture was still being written.
                missing.append(record)
                continue
            # Shapes come from the NPZ headers; the values are checked (finite)
            # when a capture is used, so opening a test does not decompress every hit.
            try:
                shapes = npz_shapes(path)
            except (OSError, ValueError, zipfile.BadZipFile) as exc:
                raise ValueError(f"Arquivo de captura ilegível: {record['file']}") from exc
            for name, shape in expected.items():
                if shapes.get(name) != shape:
                    raise ValueError('Arquivo com acelerômetros incompletos ou inválidos.'
                                     if name in ('accelerations_m_s2', 'responses_A') else
                                     'Arquivo de captura incompleto ou inválido.')
            records.append(record)
        session = cls.__new__(cls)
        session.directory, session.config = directory, config
        session.records, session.metadata = records, payload.get('acquisition', {})
        session._init_storage()
        if missing:
            names = ', '.join(f"{r['point']} ({r['status']})" for r in missing)
            session.load_warnings.append(f'{len(missing)} captura(s) sem arquivo foram ignoradas: {names}.')
        return session

    def save_manifest(self):
        payload = {'schema': 2 if self.config.additional_accelerometers else 1, 'strategy': 'roving hammer', 'axis': '+Z (normal ao plano XY)',
                   'signal_storage': 'NPZ: sinais brutos (sem linha de base, filtro ou janela); '
                                     'force_raw/accelerations_raw em unidades do equipamento, '
                                     'force_N/acceleration_m_s2 = bruto × fator; F/A são espectros derivados.',
                   'config': asdict(self.config), 'acquisition': self.metadata, 'records': self.records}
        temporary = self.directory/'session.tmp'
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        temporary.replace(self.directory/'session.json')

    def capture(self, point, data):
        if point not in [p[0] for p in self.config.points] or data.shape != (self.config.n, 2+len(self.config.sensors)):
            raise ValueError('Ponto ou quantidade de canais da captura inválidos.')
        filename, analysis, analyses = self._save_capture(self.config, data)
        record = {'point': point, 'file': filename, 'status': 'pendente',
                  'trigger': {'threshold_N': self.config.threshold, 'polarity': self.config.polarity,
                              'offset_N': self.config.trigger_offset,
                              'double_hit_gap_s': self.config.double_hit_gap},
                  **{key: analysis[key] for key in ('peak_N', 'snr_dB', 'tail_ratio', 'issues')},
                  'contact': analysis.get('contact')}
        record['sensors'] = {s['name']: {k: a[k] for k in ('tail_ratio', 'issues')} for s, a in zip(self.config.sensors, analyses)}
        self.records.append(record)
        self.save_manifest()
        return record, analysis

    def _save_capture(self, config, data, background=True):
        analyses = [analyze_hit(config.for_sensor(i), data[:, [0, 1, i+2]]) for i in range(len(config.sensors))]
        analysis = dict(analyses[0])
        if len(analyses) > 1:
            analysis['issues'] = [f"{s['name']}: {issue}" for s, a in zip(config.sensors, analyses) for issue in a['issues']]
        arrays = {} if len(analyses) == 1 else dict(accelerations_m_s2=data[:, 2:], responses_A=np.asarray([a['A'] for a in analyses]))
        filename = f'impacto_{uuid.uuid4().hex}.npz'
        # The signals are always stored raw: no baseline removal, filter or window.
        # *_raw are the equipment's engineering values; *_N / *_m_s2 = raw × factor.
        factors = np.asarray([config.force_factor, *[s['factor'] for s in config.sensors]], float)
        raw = data[:, 1:]/factors
        content = dict(time=data[:, 0], force_N=data[:, 1], acceleration_m_s2=data[:, 2], force_raw=raw[:, 0],
                       accelerations_raw=raw[:, 1:], conversion_factors=factors, F=analysis['F'], A=analysis['A'], **arrays)
        # The spectra just computed are the stored ones and, being computed now
        # from the raw record, also what post-processing would recompute.
        signature = treatment_signature(config)
        for i, a in enumerate(analyses):
            spectra = {'F': analysis['F'], 'A': a['A']}
            spectra_cache.put(('salvo', str(self.directory/filename), i, signature), spectra)
            spectra_cache.put(('bruto', str(self.directory/filename), i, signature), spectra)
        path = self.directory/filename
        def write():
            def save(temporary):
                with open(temporary, 'wb') as handle:
                    np.savez_compressed(handle, **content)
            atomic_write(path, save)
        if self.writer is not None and background:
            self._unsaved[filename] = content
            def job():
                try:
                    write()
                finally:
                    self._unsaved.pop(filename, None)
            self.writer.submit(('captura', filename), job)
        else:
            write()
        return filename, analysis, analyses

    RECENT_CAPTURES = 12

    def read_capture(self, filename, keys):
        """Arrays of a saved capture (from memory while it is still being written).

        The last captures read stay in memory (read-only), so going back and
        forth between hits does not decompress the same file again.
        """
        content = self._unsaved.get(filename)
        if content is not None:
            return {k: content[k] for k in keys}
        with self._recent_lock:
            recent = self._recent.get(filename)
            if recent is not None and all(k in recent for k in keys):
                self._recent.move_to_end(filename)
                return {k: recent[k] for k in keys}
        with np.load(self.directory/filename, allow_pickle=False) as data:
            loaded = {k: data[k] for k in keys}
        for array in loaded.values():
            array.setflags(write=False)
        with self._recent_lock:
            self._recent[filename] = {**self._recent.get(filename, {}), **loaded}
            self._recent.move_to_end(filename)
            while len(self._recent) > self.RECENT_CAPTURES:
                self._recent.popitem(last=False)
        return loaded

    def _stored_spectra(self, filename, sensor):
        def load():
            keys = ('F', 'A') if sensor == 0 else ('F', 'responses_A')
            data = self.read_capture(filename, keys)
            spectra = {'F': data['F'], 'A': data['A'] if sensor == 0 else data['responses_A'][sensor]}
            if not all(np.isfinite(v).all() for v in spectra.values()):
                raise ValueError(f'Arquivo de captura incompleto ou inválido: {filename}')
            return spectra
        return spectra_cache.get(('salvo', str(self.directory/filename), sensor, treatment_signature(self.config)), load)

    def hits(self, point, sensor=0):
        if not 0 <= sensor < len(self.config.sensors):
            raise ValueError('Acelerômetro desconhecido.')
        return [dict(self._stored_spectra(record['file'], sensor)) for record in self.records
                if record['point'] == point and record['status'] == 'aceita']

    def review(self, record, accept):
        self.set_status([record], 'aceita' if accept else 'rejeitada')

    def set_status(self, records, status):
        """One decision for several captures; averages and FRF files follow."""
        if status not in STATUSES[1:]:
            raise ValueError('Estado de captura desconhecido.')
        records = list(records)
        if any(not any(r is record for r in self.records) for record in records):
            raise ValueError('Captura não pertence ao ensaio.')
        previous = [r['status'] for r in records]
        for record in records:
            record['status'] = status
        try:
            spectra = self._spectra({r['point'] for r in records})
            self.save_manifest()
        except Exception:
            for record, state in zip(records, previous):
                record['status'] = state
            raise
        self._write_frfs(spectra)

    def delete(self, records):
        """Remove captures from the test; files move to ``excluidas/``, not erased."""
        records = list(records)
        if any(not any(r is record for r in self.records) for record in records):
            raise ValueError('Captura não pertence ao ensaio.')
        self.flush()  # the files are moved below
        removed = {id(r) for r in records}
        kept = [r for r in self.records if id(r) not in removed]
        previous, self.records = self.records, kept
        try:
            spectra = self._spectra({r['point'] for r in records})
            self.metadata.setdefault('deleted_captures', []).extend(
                {'point': r['point'], 'file': r['file'], 'status': r['status'],
                 'deleted_at': datetime.now().astimezone().isoformat(timespec='seconds')} for r in records)
            self.save_manifest()
        except Exception:
            self.records = previous
            raise
        trash = self.directory/'excluidas'
        trash.mkdir(exist_ok=True)
        for record in records:
            source = self.directory/record['file']
            if source.exists():
                source.replace(trash/record['file'])
        self._write_frfs(spectra)

    def update_processing(self, **changes):
        """Apply new treatment parameters and reprocess every saved capture.

        Raw signals are untouched; spectra and alerts are recomputed. Files are
        written under new names first, so a failure leaves the test unchanged.
        """
        if set(changes)-set(PROCESSING_KEYS):
            raise ValueError('Somente parâmetros de tratamento podem mudar durante o ensaio.')
        previous = self.config
        updated = replace(previous, **changes)
        updated.validate()
        self.flush()  # every capture is read, rewritten and the old files removed
        multi = len(updated.sensors) > 1
        written, files = [], []
        try:
            for record in self.records:
                saved = self.read_capture(record['file'], ('time', 'force_N', 'accelerations_m_s2' if multi else 'acceleration_m_s2'))
                data = np.column_stack(list(saved.values()))
                gap = record.get('trigger', {}).get('double_hit_gap_s', updated.double_hit_gap)
                c = replace(updated, double_hit_gap=gap)
                filename, analysis, analyses = self._save_capture(c, data, background=False)
                written.append(filename)
                files.append((filename, analysis, analyses))
        except Exception:
            for filename in written:
                (self.directory/filename).unlink(missing_ok=True)
            raise
        old = [dict(r) for r in self.records]
        for record, (filename, analysis, analyses) in zip(self.records, files):
            record['file'] = filename
            record.update({key: analysis[key] for key in ('peak_N', 'snr_dB', 'tail_ratio', 'issues')})
            record['contact'] = analysis.get('contact')
            record['sensors'] = {s['name']: {k: a[k] for k in ('tail_ratio', 'issues')} for s, a in zip(updated.sensors, analyses)}
        self.config = updated
        self.metadata.setdefault('processing_changes', []).append({
            'changed_at': datetime.now().astimezone().isoformat(timespec='seconds'),
            'before': {k: getattr(previous, k) for k in PROCESSING_KEYS},
            'after': {k: getattr(updated, k) for k in PROCESSING_KEYS}})
        try:
            spectra = self._spectra({p[0] for p in updated.points})
            self.save_manifest()
        except Exception:
            self.config = previous
            for record, saved in zip(self.records, old):
                record.clear()
                record.update(saved)
            self.metadata['processing_changes'].pop()
            for filename in written:
                (self.directory/filename).unlink(missing_ok=True)
            raise
        for saved in old:
            (self.directory/saved['file']).unlink(missing_ok=True)
        self._write_frfs(spectra)

    def _spectra(self, points):
        result = {}
        for point in points:
            sensors = []
            for i in range(len(self.config.sensors)):
                hits = self.hits(point, i)
                sensors.append((hits, *frf_estimates(self.config, hits)))
            result[point] = sensors
        return result

    def _write_frfs(self, spectra):
        for point, sensors in spectra.items():
            # Filenames use numeric indices, never user-supplied point names.
            index = [p[0] for p in self.config.points].index(point) + 1
            for i, (hits, freq, estimates, coherence, force_density) in enumerate(sensors):
                suffix = '' if i == 0 else f'_acelerometro_{i+1}'
                h1, h2, hv = estimates['H1'], estimates['H2'], estimates['Hv']
                # Appended column: unwrapped only where excited and coherent (NaN elsewhere).
                unwrapped = unwrap_deg(h1, reliable_phase_bins(self.config, hits, h1, coherence, force_density))
                # H2 and Hv columns are appended: earlier columns keep their positions.
                table = np.column_stack([freq, h1.real, h1.imag, abs(h1), np.angle(h1, deg=True), coherence, unwrapped,
                                         h2.real, h2.imag, abs(h2), np.angle(h2, deg=True),
                                         hv.real, hv.imag, abs(hv), np.angle(hv, deg=True)])
                path = self.directory/f'frf_ponto_{index}{suffix}.csv'
                def write(path=path, table=table):
                    atomic_write(path, lambda temporary: np.savetxt(
                        temporary, table, delimiter=';', comments='',
                        header='Hz;H1_real_m_s2_N;H1_imag_m_s2_N;H1_modulo_m_s2_N;fase_graus;coerencia;'
                               'fase_desdobrada_graus;H2_real_m_s2_N;H2_imag_m_s2_N;H2_modulo_m_s2_N;H2_fase_graus;'
                               'Hv_real_m_s2_N;Hv_imag_m_s2_N;Hv_modulo_m_s2_N;Hv_fase_graus'))
                if self.writer is None:
                    write()
                else:
                    # Text formatting is slow on long records; a newer table for
                    # the same file replaces one still waiting.
                    self.writer.submit(('frf', str(path)), write, delay=.5)
