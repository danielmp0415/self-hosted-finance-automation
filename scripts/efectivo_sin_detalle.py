#!/usr/bin/env python3
"""Crea, en la cuenta Efectivo, un gasto mensual "Efectivo sin detalle" igual a
lo retirado del cajero ese mes. Es para el historial, cuando no se anotaba en
qué se gastaba el efectivo; desde la fase 3 (Telegram) el efectivo se registra
con detalle y esto deja de hacer falta.

Antes de usarlo, la regla de Sure debe haber convertido los retiros en
transferencias a Efectivo (si no, Efectivo quedaría en negativo).

Es idempotente: cada mes lleva una clave propia, así que ejecutarlo dos veces
no duplica nada. Si un mes ya existe con otro monto, avisa y no lo toca.

Uso (desde la carpeta del proyecto):
    python3 scripts/efectivo_sin_detalle.py --origen 1234         # muestra el plan (ene → mes pasado)
    python3 scripts/efectivo_sin_detalle.py --origen 1234 --aplicar  # lo crea
    python3 scripts/efectivo_sin_detalle.py --origen 1234 --hasta 2026-11-30  # elegir el último día
"""
from __future__ import annotations

import argparse
import calendar
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

FUENTE = "finanzas-efectivo"
CATEGORIA = "Efectivo sin detalle"
TEXTO_RETIRO = "RETIRO ATM"


class Sure:
    def __init__(self, url: str, clave: str):
        self.url, self.clave = url.rstrip("/"), clave

    def pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(
            f"{self.url}{ruta}", data=datos, method=metodo,
            headers={"X-Api-Key": self.clave, "Accept": "application/json",
                     **({"Content-Type": "application/json"} if datos else {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detalle = e.read().decode(errors="replace")[:500]
            if e.code == 401:
                sys.exit("La clave API no es válida (401).")
            if e.code == 403:
                sys.exit("La clave API no tiene permiso de escritura (403).")
            sys.exit(f"Error {e.code} en {metodo} {ruta}: {detalle}")
        except urllib.error.URLError as e:
            sys.exit(f"No se pudo conectar con Sure en {self.url}: {e.reason}")

    def todas(self, ruta: str, clave: str, **filtros) -> list[dict]:
        salida, pagina = [], 1
        while True:
            q = urllib.parse.urlencode({**filtros, "per_page": 100, "page": pagina})
            r = self.pedir("GET", f"{ruta}?{q}")
            salida += r.get(clave, [])
            if pagina >= (r.get("pagination") or {}).get("total_pages", 1):
                return salida
            pagina += 1


def una_cuenta(cuentas: list[dict], texto: str) -> dict:
    c = [x for x in cuentas if texto.lower() in x["name"].lower()]
    if len(c) != 1:
        sys.exit(f"Se esperaba UNA cuenta con '{texto}' en el nombre y hay {len(c)}: "
                 + ", ".join(x["name"] for x in cuentas))
    return c[0]


def main() -> int:
    hoy = date.today()
    fin_mes_pasado = date(hoy.year, hoy.month, 1) - timedelta(days=1)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--desde", type=date.fromisoformat, default=date(2026, 1, 1))
    p.add_argument("--hasta", type=date.fromisoformat, default=fin_mes_pasado)
    p.add_argument("--origen", required=True, help="texto del nombre de la cuenta de donde salen los retiros")
    p.add_argument("--efectivo", default="Efectivo", help="texto del nombre de la cuenta de efectivo")
    p.add_argument("--aplicar", action="store_true")
    p.add_argument("--url", default=os.environ.get("SURE_URL", "http://localhost:3010"))
    a = p.parse_args()

    clave = os.environ.get("SURE_API_KEY") or getpass.getpass("Clave API de Sure (no se ve al escribir): ").strip()
    sure = Sure(a.url, clave)

    cuentas = sure.todas("/api/v1/accounts", "accounts")
    origen, efectivo = una_cuenta(cuentas, a.origen), una_cuenta(cuentas, a.efectivo)
    categorias = [c for c in sure.todas("/api/v1/categories", "categories") if c["name"] == CATEGORIA]
    if len(categorias) != 1:
        sys.exit(f"No existe la categoría '{CATEGORIA}' en Sure (ejecuta scripts/crear_categorias.py).")
    categoria = categorias[0]

    movs = sure.todas("/api/v1/transactions", "transactions", account_id=origen["id"], search=TEXTO_RETIRO,
                      start_date=a.desde.isoformat(), end_date=a.hasta.isoformat())
    retiros = [m for m in movs if TEXTO_RETIRO in m["name"].upper() and Decimal(m["amount_decimal"]) > 0]
    por_mes: dict[str, list[Decimal]] = defaultdict(list)
    for m in retiros:
        por_mes[m["date"][:7]].append(Decimal(m["amount_decimal"]))

    sin_transferir = [m for m in retiros if not m.get("transfer")]
    print(f"Retiros en {origen['name']} del {a.desde} al {a.hasta}: {len(retiros)}")
    if sin_transferir:
        print(f"AVISO: {len(sin_transferir)} retiro(s) todavía no son transferencias a {efectivo['name']}. "
              "Aplica primero la regla en Sure; si no, Efectivo quedará en negativo.")
        for m in sin_transferir[:5]:
            print(f"   {m['date']}  {m['amount_decimal']:>10}  {m['name']}")
        if a.aplicar:
            sys.exit("No se crea nada hasta que todos los retiros sean transferencias.")

    existentes = {m.get("external_id"): m for m in sure.todas(
        "/api/v1/transactions", "transactions", account_id=efectivo["id"], search=CATEGORIA)}

    print(f"\n{'Mes':8} {'Retiros':>7} {'Monto':>14}  Estado")
    for mes in sorted(por_mes):
        montos = por_mes[mes]
        total = sum(montos, Decimal(0))
        clave_mes = f"efectivo-sin-detalle-{mes}"
        anio, m = map(int, mes.split("-"))
        fecha = min(date(anio, m, calendar.monthrange(anio, m)[1]), a.hasta)
        previo = existentes.get(clave_mes)
        if previo:
            if Decimal(previo["amount_decimal"]) != total:
                estado = f"YA EXISTE con {previo['amount_decimal']}: revísalo a mano"
            else:
                estado = "ya existe"
        elif a.aplicar:
            sure.pedir("POST", "/api/v1/transactions", {"transaction": {
                "account_id": efectivo["id"], "date": fecha.isoformat(), "amount": f"{total:.2f}",
                "nature": "expense", "name": f"Efectivo sin detalle ({m:02d}/{anio})",
                "notes": f"{len(montos)} retiro(s) de cajero en {m:02d}/{anio}. Gasto en efectivo sin registrar.",
                "category_id": categoria["id"], "external_id": clave_mes, "source": FUENTE,
            }})
            estado = "creado"
        else:
            estado = "por crear"
        print(f"{mes:8} {len(montos):>7} {total:>14,.2f}  {estado}")
    if not a.aplicar:
        print("\nPlan listo. Ejecuta con --aplicar para crearlos.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
