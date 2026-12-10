"""Une varios archivos de UNA misma cuenta en una sola lista lista para importar.

Cuenta corriente
  - Fuente de las transacciones: los reportes de movimientos (CSV/Excel), que
    traen el comercio. Si dos reportes se solapan (p. ej. ambos incluyen el
    01/03), lo repetido se cuenta una sola vez, pero dos movimientos idénticos
    reales del mismo día se conservan (se toma el máximo por archivo, no la suma).
  - El balance final sale del reporte que llega hasta el día de descarga; hacia
    atrás se reconstruye el balance de cada día.
  - Los estados oficiales en PDF sirven de ANCLAS: su saldo inicial y final deben
    coincidir con el balance reconstruido, y sus movimientos con los del reporte.

Tarjeta de crédito
  - Fuente: los estados oficiales (traen comercio y totales); deben encadenarse
    (saldo final de uno = saldo inicial del siguiente).
  - Lo posterior al último corte sale del reporte de movimientos.

Uso:
  python -m lector.unir /estados/corriente --desde 2026-01-01
  python -m lector.unir /estados/visa --desde 2026-01-01 --csv /estados/visa.csv
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from .extractos import leer
from .conciliar import comparar
from .modelo import Estado, Transaccion

CERO = Decimal("0.00")


def _proceso(t: Transaccion) -> date:
    return t.fecha_proceso or t.fecha


def _clave(t: Transaccion) -> tuple:
    return (_proceso(t), t.monto, t.descripcion_original, t.referencia)


def _unir_reportes(reportes: list[Estado], r: Estado) -> list[Transaccion]:
    """Une reportes solapados sin duplicar ni perder movimientos idénticos reales."""
    reportes = sorted(reportes, key=lambda e: (e.periodo_desde or date.min))
    for a, b in zip(reportes, reportes[1:]):
        if a.periodo_hasta and b.periodo_desde and b.periodo_desde > a.periodo_hasta + timedelta(days=1):
            r.errores.append(
                f"hueco entre reportes: uno termina el {a.periodo_hasta:%d/%m/%Y} y el siguiente "
                f"empieza el {b.periodo_desde:%d/%m/%Y}"
            )
    maximo: Counter = Counter()
    ejemplo: dict[tuple, Transaccion] = {}
    orden: dict[tuple, tuple] = {}
    for i, e in enumerate(reportes):
        cuenta = Counter(_clave(t) for t in e.transacciones)
        for t in e.transacciones:
            k = _clave(t)
            ejemplo.setdefault(k, t)
            orden.setdefault(k, (i, t.linea))
        for k, n in cuenta.items():
            maximo[k] = max(maximo[k], n)
    repetidas = sum(sum(1 for t in e.transacciones) for e in reportes) - sum(maximo.values())
    if repetidas:
        r.comprobaciones.append(f"{repetidas} movimiento(s) repetidos por el solape entre reportes se contaron una vez")
    salida = []
    for k in sorted(maximo, key=lambda k: (k[0], orden[k])):
        salida += [ejemplo[k]] * maximo[k]
    return salida


def unir(estados: list[Estado], desde: date | None = None) -> Estado:
    validos = [e for e in estados if e.valido]
    cuentas = {e.cuenta for e in validos if e.cuenta}
    tipos = {e.tipo for e in validos}
    r = Estado(banco="BancoXYZ", tipo=next(iter(tipos), "desconocido"), formato="unido",
               cuenta=next(iter(cuentas), None))
    for e in estados:
        if not e.valido:
            r.errores.append(f"un archivo tiene errores y no se usa: {e.errores[0]}")
    if len(cuentas) > 1 or len(tipos) > 1:
        r.errores.append(f"los archivos son de cuentas distintas: {sorted(cuentas)} / {sorted(tipos)}")
        return r

    reportes = [e for e in validos if e.formato != "pdf"]
    oficiales = sorted((e for e in validos if e.formato == "pdf"), key=lambda e: e.periodo_desde)

    if r.tipo == "corriente":
        _unir_corriente(r, reportes, oficiales, desde)
    else:
        _unir_tarjeta(r, reportes, oficiales, desde)
    if r.transacciones:
        r.periodo_desde = min(_proceso(t) for t in r.transacciones)
        r.periodo_hasta = max(_proceso(t) for t in r.transacciones)
        r.fecha_saldo_inicial = min(t.fecha for t in r.transacciones) - timedelta(days=1)
    for n, t in enumerate(r.transacciones, 1):
        t.linea = n
    return r


def _unir_corriente(r: Estado, reportes: list[Estado], oficiales: list[Estado], desde: date | None) -> None:
    if not reportes:
        r.errores.append("para la cuenta corriente hacen falta los reportes de movimientos (CSV)")
        return
    todas = _unir_reportes(reportes, r)

    ultimo = max(reportes, key=lambda e: e.periodo_hasta or date.min)
    if ultimo.saldo_final is None:
        r.errores.append("el reporte más reciente no trae el balance final: descárgalo hasta el día de hoy")
        return
    final = ultimo.saldo_final

    def balance_al_cierre(d: date) -> Decimal:
        return final - sum((t.monto for t in todas if _proceso(t) > d), CERO)

    inicio_cubierto = min(e.periodo_desde for e in reportes if e.periodo_desde)
    for o in oficiales:
        if o.periodo_desde < inicio_cubierto:
            r.avisos.append(f"el estado {o.periodo_desde}→{o.periodo_hasta} empieza antes que los reportes; no se usa como ancla")
            continue
        ini, fin = balance_al_cierre(o.periodo_desde - timedelta(days=1)), balance_al_cierre(o.periodo_hasta)
        ok = (ini == o.saldo_inicial, fin == o.saldo_final)
        c = comparar(Estado(banco="", tipo="corriente", formato="unido", transacciones=todas,
                            periodo_desde=inicio_cubierto, periodo_hasta=ultimo.periodo_hasta), o)
        if all(ok) and c.cuadra:
            r.comprobaciones.append(
                f"ancla {o.periodo_desde:%d/%m}→{o.periodo_hasta:%d/%m/%Y}: saldos {o.saldo_inicial} → "
                f"{o.saldo_final} y {c.emparejadas} movimientos coinciden con el estado oficial"
            )
        else:
            detalle = []
            if not ok[0]:
                detalle.append(f"saldo inicial reconstruido {ini} ≠ oficial {o.saldo_inicial}")
            if not ok[1]:
                detalle.append(f"saldo final reconstruido {fin} ≠ oficial {o.saldo_final}")
            detalle += [f"falta {_proceso(t)} {t.monto} {t.descripcion_original}" for t in c.faltan[:5]]
            detalle += [f"sobra {_proceso(t)} {t.monto} {t.descripcion_original}" for t in c.sobran[:5]]
            r.errores.append(f"ancla {o.periodo_desde:%d/%m}→{o.periodo_hasta:%d/%m/%Y} NO cuadra: " + "; ".join(detalle))
    if not oficiales:
        r.avisos.append("sin estados oficiales de la cuenta corriente: no hay anclas para comprobar que no falte nada")

    corte = desde or inicio_cubierto
    r.transacciones = [t for t in todas if _proceso(t) >= corte]
    r.saldo_inicial = balance_al_cierre(corte - timedelta(days=1))
    r.saldo_final = final


def _unir_tarjeta(r: Estado, reportes: list[Estado], oficiales: list[Estado], desde: date | None) -> None:
    if not oficiales:
        r.errores.append("para la tarjeta hacen falta los estados oficiales en PDF")
        return
    for a, b in zip(oficiales, oficiales[1:]):
        if a.saldo_final != b.saldo_inicial:
            r.errores.append(
                f"los estados no encadenan: el de corte {a.periodo_hasta:%d/%m/%Y} termina en {a.saldo_final} "
                f"y el siguiente empieza en {b.saldo_inicial}. ¿Falta un mes?"
            )
        elif (b.periodo_desde - a.periodo_hasta).days > 1:
            r.errores.append(f"falta el estado entre {a.periodo_hasta:%d/%m/%Y} y {b.periodo_desde:%d/%m/%Y}")
    if len(oficiales) > 1 and not any("encadenan" in x or "falta el estado" in x for x in r.errores):
        r.comprobaciones.append(f"{len(oficiales)} estados encadenados sin huecos ({oficiales[0].periodo_desde} → {oficiales[-1].periodo_hasta})")

    todas = [t for o in oficiales for t in o.transacciones]
    fin_oficial = oficiales[-1].periodo_hasta
    # Lo posterior al último corte viene del reporte, sin repetir lo que ya está en un estado.
    cola: list[Transaccion] = []
    if reportes:
        inicio_rep = min(e.periodo_desde for e in reportes if e.periodo_desde)
        if inicio_rep > fin_oficial + timedelta(days=1):
            r.errores.append(
                f"faltan movimientos entre el último corte ({fin_oficial:%d/%m/%Y}) y el inicio del reporte "
                f"({inicio_rep:%d/%m/%Y}): descarga el reporte desde el {fin_oficial + timedelta(days=1):%d/%m/%Y}"
            )
        unidos = _unir_reportes(reportes, r)   # sin duplicar si los reportes se solapan
        recientes = [t for t in unidos if t.fecha > fin_oficial - timedelta(days=5)]
        usadas = Counter((t.fecha, t.monto) for t in oficiales[-1].transacciones)
        for t in sorted(recientes, key=lambda t: t.fecha):
            k = next(((t.fecha + timedelta(days=d), t.monto) for d in (0, -1, 1, -2, 2, -3, 3)
                      if usadas[(t.fecha + timedelta(days=d), t.monto)] > 0), None)
            if k:
                usadas[k] -= 1
            else:
                cola.append(t)
        if cola:
            r.comprobaciones.append(f"{len(cola)} movimiento(s) posteriores al último corte tomados del reporte (sin validar todavía)")
    todas += cola

    saldo = oficiales[0].saldo_inicial
    corte = desde or oficiales[0].periodo_desde
    if corte < oficiales[0].periodo_desde:
        if oficiales[0].saldo_inicial == CERO:
            r.comprobaciones.append(
                f"el primer estado ({oficiales[0].periodo_desde:%d/%m/%Y}) empieza con saldo 0: "
                "el historial de la tarjeta está completo desde ahí"
            )
        else:
            r.avisos.append(f"no hay estados antes del {oficiales[0].periodo_desde:%d/%m/%Y}: el historial empieza ahí")
        corte = oficiales[0].periodo_desde
    antes = [t for t in todas if _proceso(t) < corte]
    r.saldo_inicial = saldo - sum((t.monto for t in antes), CERO)   # deuda: un consumo (negativo) la aumenta
    r.transacciones = [t for t in todas if _proceso(t) >= corte]
    r.saldo_final = r.saldo_inicial - sum((t.monto for t in r.transacciones), CERO)


def expandir(argumentos: list[str]) -> list[Path]:
    """Acepta carpetas, comodines o archivos. Las carpetas se leen dentro del
    contenedor, así no depende de que la terminal del host expanda el '*'."""
    import glob
    rutas: list[Path] = []
    for arg in argumentos:
        p = Path(arg)
        if p.is_dir():
            rutas += sorted(x for x in p.iterdir() if x.is_file())
        elif any(c in arg for c in "*?["):
            rutas += sorted(Path(x) for x in glob.glob(arg) if Path(x).is_file())
        else:
            rutas.append(p)
    return [p for p in rutas if not p.name.startswith(".") and "Zone.Identifier" not in p.name]


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m lector.unir", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("archivos", nargs="+")
    p.add_argument("--desde", type=date.fromisoformat, help="primer día del historial (AAAA-MM-DD)")
    p.add_argument("--csv", help="guardar aquí el CSV para Sure (solo si no hay errores)")
    a = p.parse_args()

    rutas = expandir(a.archivos)
    if not rutas:
        print("No se encontró ningún archivo en: " + " ".join(a.archivos))
        return 1
    print("Archivos: " + ", ".join(p.name for p in rutas))
    estados = [leer(p.name, p.read_bytes()) for p in rutas]
    r = unir(estados, a.desde)
    print(f"Cuenta ••{r.cuenta or '?'} ({r.tipo}): {len(r.transacciones)} movimientos {r.periodo_desde} → {r.periodo_hasta}")
    if r.saldo_inicial is not None:
        print(f"  Saldo inicial para Sure: {r.saldo_inicial} con fecha {r.fecha_saldo_inicial}"
              + ("  (en la tarjeta es lo que se debía)" if r.tipo == "tarjeta_credito" else ""))
        print(f"  Saldo final calculado: {r.saldo_final}")
    for c in r.comprobaciones:
        print(f"  ✓ {c}")
    for x in r.avisos:
        print(f"  ! {x}")
    for x in r.errores:
        print(f"  ✗ {x}")
    print("  LISTO PARA IMPORTAR" if r.valido else "  NO VÁLIDO: no importar")
    if a.csv and r.valido:
        Path(a.csv).write_text(r.csv_sure(), encoding="utf-8")
        print(f"  CSV guardado en {a.csv}")
    return 0 if r.valido else 1


if __name__ == "__main__":
    sys.exit(main())
