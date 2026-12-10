"""Uso por línea de comandos (para probar sin n8n):

  python -m lector estado.pdf               resumen y validación
  python -m lector estado.pdf --csv out.csv además guarda el CSV para Sure
  python -m lector estado.pdf --json        todo en JSON
"""
import argparse
import json
import sys
from pathlib import Path

from datetime import timedelta

from .extractos import leer
from .conciliar import comparar


def main() -> int:
    p = argparse.ArgumentParser(prog="lector")
    p.add_argument("archivo")
    p.add_argument("--csv", help="guardar el CSV para Sure en esta ruta")
    p.add_argument("--json", action="store_true", help="imprimir el resultado completo en JSON")
    p.add_argument("--validar-con", metavar="ESTADO_PDF",
                   help="comparar este reporte de movimientos con el estado oficial del mismo periodo")
    a = p.parse_args()

    ruta = Path(a.archivo)
    e = leer(ruta.name, ruta.read_bytes())
    if a.json:
        print(json.dumps(e.a_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"{ruta.name}: {e.tipo} ({e.formato}) cuenta ••{e.cuenta or '?'}  {e.periodo_desde} → {e.periodo_hasta}")
        print(f"  saldo inicial {e.saldo_inicial}  saldo final {e.saldo_final}  movimientos {len(e.transacciones)}")
        for c in e.comprobaciones:
            print(f"  ✓ {c}")
        for x in e.avisos:
            print(f"  ! {x}")
        for x in e.errores:
            print(f"  ✗ {x}")
        print("  VÁLIDO" if e.valido else "  NO VÁLIDO: no importar")
    if a.validar_con:
        ruta_o = Path(a.validar_con)
        oficial = leer(ruta_o.name, ruta_o.read_bytes())
        if not oficial.valido:
            print(f"El estado oficial {ruta_o.name} tiene errores; no se puede comparar.")
            return 1
        r = comparar(e, oficial)
        print(f"\nComparación con {ruta_o.name} ({r.periodo[0]} → {r.periodo[1]}):")
        print(f"  {r.emparejadas} de {len(oficial.transacciones)} movimientos del estado están en el reporte")
        for x in r.avisos:
            print(f"  ! {x}")
        for t in r.faltan:
            print(f"  ✗ falta en el reporte: {(t.fecha_proceso or t.fecha)} {t.monto} {t.descripcion_original}")
        for t in r.sobran:
            print(f"  ✗ sobra en el reporte: {(t.fecha_proceso or t.fecha)} {t.monto} {t.descripcion_original}")
        if r.cuadra:
            print("  CUADRA: el reporte está completo para ese periodo")
            if oficial.saldo_inicial is not None:
                print(f"  Saldo al {r.periodo[0] - timedelta(days=1)}: {oficial.saldo_inicial} (según el estado oficial)")
        else:
            print("  NO CUADRA")
            return 1
    if a.csv:
        if not e.valido:
            print("No se guarda el CSV porque el estado tiene errores.", file=sys.stderr)
            return 1
        Path(a.csv).write_text(e.csv_sure(), encoding="utf-8")
        print(f"  CSV guardado en {a.csv}")
    return 0 if e.valido else 1


if __name__ == "__main__":
    sys.exit(main())
