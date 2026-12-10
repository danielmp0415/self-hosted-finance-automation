#!/usr/bin/env python3
"""Sube a Sure el CSV que generó `lector.unir`, SIN publicarlo.

Después lo revisas en Sure (Importaciones) y lo publicas tú. Nada se crea en
tus cuentas hasta que pulses "Publicar".

Uso (desde la carpeta del proyecto):
    python3 scripts/subir_importacion.py estados/corriente.csv --cuenta 1234            # muestra el plan
    python3 scripts/subir_importacion.py estados/corriente.csv --cuenta 1234 --aplicar  # lo sube

--cuenta son los últimos 4 dígitos que pusiste en el NOMBRE de la cuenta en Sure.
Pide la clave API (Lectura/escritura) sin mostrarla, o la toma de SURE_API_KEY.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import io
import json
import os
import sys
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path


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
                sys.exit("La clave API no tiene permiso de escritura (403). Usa una de Lectura/escritura.")
            sys.exit(f"Error {e.code} en {metodo} {ruta}: {detalle}")
        except urllib.error.URLError as e:
            sys.exit(f"No se pudo conectar con Sure en {self.url}: {e.reason}. ¿Está levantado?")

    def cuentas(self) -> list[dict]:
        todas, pagina = [], 1
        while True:
            r = self.pedir("GET", f"/api/v1/accounts?per_page=100&page={pagina}")
            todas += r.get("accounts", [])
            if pagina >= (r.get("pagination") or {}).get("total_pages", 1):
                return todas
            pagina += 1


def resumen_csv(texto: str) -> dict:
    filas = list(csv.DictReader(io.StringIO(texto)))
    if not filas or set(filas[0]) != {"date", "amount", "name", "notes"}:
        sys.exit("El archivo no es un CSV generado por lector.unir (columnas date, amount, name, notes).")
    montos = [Decimal(f["amount"]) for f in filas]
    return {
        "filas": len(filas),
        "desde": min(f["date"] for f in filas),
        "hasta": max(f["date"] for f in filas),
        "entradas": sum((m for m in montos if m > 0), Decimal(0)),
        "salidas": -sum((m for m in montos if m < 0), Decimal(0)),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("csv")
    p.add_argument("--cuenta", required=True, help="últimos 4 dígitos que aparecen en el nombre de la cuenta en Sure")
    p.add_argument("--aplicar", action="store_true", help="subir de verdad (sin esto solo muestra el plan)")
    p.add_argument("--forzar", action="store_true", help="subir aunque ya haya una importación pendiente en esa cuenta")
    p.add_argument("--moneda", default=os.environ.get("LECTOR_MONEDA"), required="LECTOR_MONEDA" not in os.environ,
                   help="código de la moneda del CSV (por defecto, LECTOR_MONEDA)")
    p.add_argument("--url", default=os.environ.get("SURE_URL", "http://localhost:3010"))
    a = p.parse_args()

    ruta = Path(a.csv)
    if not ruta.is_file():
        sys.exit(f"No existe {ruta}")
    texto = ruta.read_text(encoding="utf-8")
    r = resumen_csv(texto)

    clave = os.environ.get("SURE_API_KEY") or getpass.getpass("Clave API de Sure (no se ve al escribir): ").strip()
    sure = Sure(a.url, clave)

    candidatas = [c for c in sure.cuentas() if a.cuenta in c["name"]]
    if len(candidatas) != 1:
        nombres = ", ".join(c["name"] for c in sure.cuentas()) or "(ninguna)"
        sys.exit(f"Se esperaba UNA cuenta con '{a.cuenta}' en el nombre y hay {len(candidatas)}. Cuentas: {nombres}")
    cuenta = candidatas[0]

    print(f"Archivo:  {ruta.name}: {r['filas']} movimientos, {r['desde']} → {r['hasta']}")
    print(f"          entradas {r['entradas']:,.2f} · salidas {r['salidas']:,.2f} {a.moneda}")
    print(f"Destino:  {cuenta['name']} ({cuenta['account_type']}, {cuenta['currency']}), saldo actual en Sure {cuenta['balance']}")
    if cuenta["currency"] != a.moneda:
        sys.exit(f"La cuenta no está en {a.moneda} y el CSV sí. Revisa la cuenta en Sure.")

    pendientes = sure.pedir("GET", "/api/v1/imports?status=pending&per_page=100").get("data", [])
    if any(i.get("account_id") == cuenta["id"] for i in pendientes) and not a.forzar:
        sys.exit("Ya hay una importación PENDIENTE para esta cuenta. Revísala o bórrala en Sure "
                 "(Importaciones) antes de subir otra, o usa --forzar.")

    if not a.aplicar:
        print("\nPlan listo. Ejecuta lo mismo con --aplicar para subirlo (quedará SIN publicar).")
        return 0

    creada = sure.pedir("POST", "/api/v1/imports", {
        "type": "TransactionImport",
        "account_id": cuenta["id"],
        "raw_file_content": texto,
        "date_col_label": "date",
        "amount_col_label": "amount",
        "name_col_label": "name",
        "notes_col_label": "notes",
        "date_format": "%Y-%m-%d",
        "number_format": "1,234.56",
        "signage_convention": "inflows_positive",
        "col_sep": ",",
        "publish": "false",
    })["data"]
    detalle = creada.get("status_detail") or {}
    print(f"\nSubido SIN publicar. Importación {creada['id']} (estado: {creada['status']}).")
    if detalle:
        print(f"Detalle: {json.dumps(detalle, ensure_ascii=False)}")
    print(f"Revísala y publícala en: {a.url}/imports/{creada['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
