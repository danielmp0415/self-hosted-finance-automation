"""Compara el reporte de movimientos (CSV/Excel, que trae el comercio pero no el
balance) con el estado de cuenta oficial en PDF (que trae balance y totales
pero no el comercio). Si cuadran, el reporte está completo para ese periodo.

Se compara por fecha de aplicación y monto: primero coincidencias exactas,
después con hasta 3 días de diferencia (por si el banco fecha distinto).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .modelo import Estado, Transaccion


@dataclass
class Resultado:
    periodo: tuple[date, date]
    emparejadas: int = 0
    faltan: list[Transaccion] = field(default_factory=list)   # en el PDF, no en el reporte
    sobran: list[Transaccion] = field(default_factory=list)   # en el reporte, no en el PDF
    avisos: list[str] = field(default_factory=list)

    @property
    def cuadra(self) -> bool:
        return not self.faltan and not self.sobran

    def a_dict(self) -> dict:
        def t(x: Transaccion) -> dict:
            return {"fecha": x.fecha.isoformat(), "fecha_proceso": x.fecha_proceso.isoformat() if x.fecha_proceso else None, "monto": f"{x.monto:.2f}",
                    "descripcion": x.descripcion_original}
        return {
            "periodo_desde": self.periodo[0].isoformat(), "periodo_hasta": self.periodo[1].isoformat(),
            "cuadra": self.cuadra, "emparejadas": self.emparejadas,
            "faltan_en_reporte": [t(x) for x in self.faltan],
            "sobran_en_reporte": [t(x) for x in self.sobran],
            "avisos": self.avisos,
        }


def _fecha_proceso(t: Transaccion) -> date:
    return t.fecha_proceso or t.fecha


def _fecha_compra(t: Transaccion) -> date:
    return t.fecha



def comparar(reporte: Estado, oficial: Estado, tolerancia_dias: int = 3) -> Resultado:
    if not (oficial.periodo_desde and oficial.periodo_hasta):
        raise ValueError("el estado oficial no tiene periodo")
    # En la cuenta corriente se compara por fecha de aplicación; en la tarjeta,
    # por fecha de la transacción (la que muestran el reporte y el estado).
    fecha_de = _fecha_proceso if oficial.tipo == "corriente" else _fecha_compra
    desde, hasta = oficial.periodo_desde, oficial.periodo_hasta
    r = Resultado(periodo=(desde, hasta))

    if reporte.cuenta and oficial.cuenta and reporte.cuenta != oficial.cuenta:
        r.avisos.append(f"las cuentas no coinciden: reporte ••{reporte.cuenta}, estado ••{oficial.cuenta}")
    if reporte.periodo_desde and reporte.periodo_hasta:
        if reporte.periodo_desde > desde or reporte.periodo_hasta < hasta:
            r.avisos.append(
                f"el reporte ({reporte.periodo_desde} → {reporte.periodo_hasta}) no cubre todo el "
                f"periodo del estado ({desde} → {hasta}): lo que quede fuera aparecerá como faltante"
            )

    margen = timedelta(days=tolerancia_dias)
    candidatas = [t for t in reporte.transacciones if desde - margen <= fecha_de(t) <= hasta + margen]

    libres: dict[tuple[date, Decimal], list[Transaccion]] = defaultdict(list)
    for t in candidatas:
        libres[(fecha_de(t), t.monto)].append(t)

    pendientes = []
    for o in oficial.transacciones:
        clave = (fecha_de(o), o.monto)
        if libres.get(clave):
            libres[clave].pop(0)
            r.emparejadas += 1
        else:
            pendientes.append(o)

    for o in pendientes:
        encontrada = False
        for dias in range(1, tolerancia_dias + 1):
            for d in (fecha_de(o) - timedelta(days=dias), fecha_de(o) + timedelta(days=dias)):
                if libres.get((d, o.monto)):
                    libres[(d, o.monto)].pop(0)
                    r.emparejadas += 1
                    encontrada = True
                    break
            if encontrada:
                break
        if not encontrada:
            r.faltan.append(o)

    # Lo que sobra del reporte solo cuenta si cae dentro del periodo del estado.
    r.sobran = sorted(
        (t for lista in libres.values() for t in lista if desde <= fecha_de(t) <= hasta),
        key=fecha_de,
    )
    return r
