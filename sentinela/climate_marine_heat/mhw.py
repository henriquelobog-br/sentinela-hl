"""Ondas de calor marinhas (Hobday et al. 2016; categorias de Hobday et al. 2018) sobre a media diaria de uma caixa.

Mesmo calculo do plano (validado em 14/12/2026): climatologia por dia do ano (366 dias; fev-29 so em ano bissexto),
janela de 11 dias na linha de base, percentil 90 (interpolacao linear), suavizacao circular de 31 dias; evento =
>= 5 dias seguidos acima do limiar, unindo lacunas de ate 2 dias; categoria pela razao (SST - clim)/(p90 - clim)
no pico: I < 2, II < 3, III < 4, IV >= 4.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise

import numpy as np

MIN_DURATION = 5
MAX_GAP = 2
WINDOW_HALF = 5
SMOOTH = 31


def doy366(day: date) -> int:
    j = day.timetuple().tm_yday
    leap = day.year % 4 == 0 and (day.year % 100 != 0 or day.year % 400 == 0)
    if not leap and j >= 60:
        j += 1
    return j


def _smooth(a: np.ndarray) -> np.ndarray:
    half = SMOOTH // 2
    ext = np.concatenate([a[-half:], a, a[:half]])
    return np.convolve(ext, np.ones(SMOOTH) / SMOOTH, "valid")


def climatology(days: list[date], sst: np.ndarray, baseline: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """(clim, p90) indexados 1..366 (indice 0 nao usado)."""
    doy = np.array([doy366(d) for d in days])
    year = np.array([d.year for d in days])
    base = (year >= baseline[0]) & (year <= baseline[1])
    expected = sum(366 if (y % 4 == 0) else 365 for y in range(baseline[0], baseline[1] + 1))
    if int(base.sum()) != expected or np.isnan(sst[base]).any():
        raise ValueError(f"linha de base {baseline[0]}-{baseline[1]} incompleta ({int(base.sum())}/{expected} dias)")
    mean = np.zeros(366)
    p90 = np.zeros(366)
    for j in range(1, 367):
        window = [((j - 1 + k) % 366) + 1 for k in range(-WINDOW_HALF, WINDOW_HALF + 1)]
        v = sst[base & np.isin(doy, window)]
        mean[j - 1] = v.mean()
        p90[j - 1] = np.percentile(v, 90)
    return np.concatenate([[np.nan], _smooth(mean)]), np.concatenate([[np.nan], _smooth(p90)])


@dataclass(frozen=True)
class Event:
    start: date
    end: date
    duration: int
    peak: date
    intensity_max: float
    intensity_mean: float
    intensity_cumulative: float
    category: int
    ongoing: bool


@dataclass(frozen=True)
class Day:
    day: date
    sst: float
    clim: float
    p90: float
    in_event: bool
    category: int  # 0 fora de evento ou abaixo do limiar; 1-4 = I-IV


def detect(days: list[date], sst: np.ndarray, clim: np.ndarray, p90: np.ndarray) -> tuple[list[Day], list[Event]]:
    if any((b - a).days != 1 for a, b in pairwise(days)):
        raise ValueError("serie diaria com lacunas")
    doy = np.array([doy366(d) for d in days])
    c = clim[doy]
    th = p90[doy]
    above = sst > th
    runs: list[list[int]] = []
    i, n = 0, len(days)
    while i < n:
        if above[i]:
            j = i
            while j + 1 < n and above[j + 1]:
                j += 1
            if j - i + 1 >= MIN_DURATION:
                runs.append([i, j])
            i = j + 1
        else:
            i += 1
    joined: list[list[int]] = []
    for r in runs:
        if joined and r[0] - joined[-1][1] - 1 <= MAX_GAP:
            joined[-1][1] = r[1]
        else:
            joined.append(list(r))
    ratio = (sst - c) / (th - c)
    in_event = np.zeros(n, dtype=bool)
    events: list[Event] = []
    for a, b in joined:
        in_event[a : b + 1] = True
        inten = sst[a : b + 1] - c[a : b + 1]
        k = int(np.argmax(inten))
        r = ratio[a + k]
        cat = 1 if r < 2 else 2 if r < 3 else 3 if r < 4 else 4
        events.append(Event(
            start=days[a], end=days[b], duration=b - a + 1, peak=days[a + k],
            intensity_max=round(float(inten[k]), 4), intensity_mean=round(float(inten.mean()), 4),
            intensity_cumulative=round(float(inten.sum()), 4), category=cat, ongoing=b == n - 1,
        ))
    out = []
    for idx, d in enumerate(days):
        cat = 0
        if in_event[idx] and ratio[idx] >= 1:
            cat = int(min(4, np.floor(ratio[idx])))
        out.append(Day(d, round(float(sst[idx]), 4), round(float(c[idx]), 4), round(float(th[idx]), 4),
                       bool(in_event[idx]), cat))
    return out, events
