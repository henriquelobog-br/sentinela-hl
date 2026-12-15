"""Sistema do carbonato via PyCO2SYS (GPLv3, dependencia SO do pipeline; nunca vai para o navegador).

Entrada: TA e DIC (umol/kg) medidos a 25 C e 0 dbar; saida nas condicoes in situ (temperatura medida e
pressao da camada). Opcoes = as do HOT: escala total, K1/K2 de Mehrbach refit por Dickson & Millero (1987),
KSO4 de Dickson (1990), boro total de Uppstrom (1974).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .sources import CARBONATE_OPTIONS, PYCO2SYS_VERSION


class CarbonateError(RuntimeError):
    pass


@dataclass(frozen=True)
class CarbonateInput:
    dic: float
    ta: float
    salinity: float
    temp_c: float
    pressure_dbar: float
    phosphate: float
    silicate: float


@dataclass(frozen=True)
class CarbonateOutput:
    ph_insitu: float
    ph_25c: float
    pco2_insitu: float
    omega_aragonite: float


def _pyco2():
    import PyCO2SYS as pyco2  # import tardio: so o pipeline precisa

    if getattr(pyco2, "__version__", None) != PYCO2SYS_VERSION:
        raise CarbonateError(f"PyCO2SYS {getattr(pyco2, '__version__', '?')} != {PYCO2SYS_VERSION} (versao travada)")
    return pyco2


def compute(inputs: Sequence[CarbonateInput]) -> list[CarbonateOutput]:
    if not inputs:
        return []
    pyco2 = _pyco2()
    arr = lambda attr: np.array([getattr(i, attr) for i in inputs], dtype=float)  # noqa: E731
    res = pyco2.sys(
        par1=arr("ta"), par1_type=1, par2=arr("dic"), par2_type=2, salinity=arr("salinity"),
        temperature=25.0, pressure=0.0, temperature_out=arr("temp_c"), pressure_out=arr("pressure_dbar"),
        total_phosphate=arr("phosphate"), total_silicate=arr("silicate"), **CARBONATE_OPTIONS,
    )
    out: list[CarbonateOutput] = []
    for k in range(len(inputs)):
        vals = (float(res["pH_out"][k]), float(res["pH"][k]), float(res["pCO2_out"][k]), float(res["saturation_aragonite_out"][k]))
        if not all(np.isfinite(v) for v in vals):
            raise CarbonateError(f"PyCO2SYS nao convergiu na amostra {k}")
        out.append(CarbonateOutput(*vals))
    return out
