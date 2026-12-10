#!/usr/bin/env python3
"""Crea en Sure el árbol de categorías acordado (fase 2), usando la API.

Es idempotente: si una categoría ya existe (mismo nombre), no la toca. Se puede
ejecutar varias veces, por ejemplo después de añadir una categoría a la lista.

Uso (desde la carpeta del proyecto):
    python3 scripts/crear_categorias.py            # muestra lo que haría
    python3 scripts/crear_categorias.py --aplicar  # lo crea

Pide la clave API (Configuración → Clave API, de Lectura/escritura) sin
mostrarla. También puede venir en la variable SURE_API_KEY.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request

# (nombre, color, icono de lucide o None para que Sure elija, [subcategorías])
ARBOL = [
    ("Ingresos", "#22c55e", "circle-dollar-sign", ["Salario", "Otros ingresos"]),
    ("Comida", "#f97316", "utensils", ["Supermercado", "Comida preparada"]),
    ("Transporte", "#0ea5e9", "bus", ["Uber y taxi", "Combustible", "Transporte público", "Peajes y parqueo"]),
    ("Vivienda", "#b45309", "home", ["Alquiler"]),
    ("Servicios", "#eab308", "lightbulb", ["Teléfono", "Internet", "Luz", "Agua"]),
    ("Salud y cuidado personal", "#4da568", "pill", ["Gym", "Farmacia", "Médico", "Seguro", "Barbería"]),
    ("Familia", "#61c9ea", "hand-helping", ["Donaciones", "Regalos y ayudas"]),
    ("Suscripciones", "#6366f1", "wifi", ["Streaming", "Apps y software"]),
    ("Ocio y salidas", "#a855f7", "drama", ["Restaurantes y bares", "Cine y eventos"]),
    ("Ropa y compras", "#3b82f6", "shopping-cart", []),
    ("Educación", "#805dee", None, []),
    ("Comisiones, intereses e impuestos", "#6b7280", "receipt", ["Comisiones bancarias", "Intereses", "Impuestos"]),
    ("Efectivo sin detalle", "#737373", None, []),
    ("Imprevistos / Otros", "#db5a54", None, []),
]


class Sure:
    def __init__(self, url: str, clave: str):
        self.url = url.rstrip("/")
        self.clave = clave

    def _pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict:
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        req = urllib.request.Request(
            f"{self.url}{ruta}", data=datos, method=metodo,
            headers={"X-Api-Key": self.clave, "Accept": "application/json",
                     **({"Content-Type": "application/json"} if datos else {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detalle = e.read().decode(errors="replace")[:300]
            if e.code == 401:
                sys.exit("La clave API no es válida (401). Revisa que la copiaste completa.")
            if e.code == 403:
                sys.exit("La clave API no tiene permiso de escritura (403). Crea una de Lectura/escritura.")
            sys.exit(f"Error {e.code} en {metodo} {ruta}: {detalle}")
        except urllib.error.URLError as e:
            sys.exit(f"No se pudo conectar con Sure en {self.url}: {e.reason}. ¿Está levantado?")

    def categorias(self) -> list[dict]:
        todas, pagina = [], 1
        while True:
            r = self._pedir("GET", f"/api/v1/categories?per_page=100&page={pagina}")
            todas += r.get("categories", [])
            if pagina >= r.get("pagination", {}).get("total_pages", 1):
                return todas
            pagina += 1

    def crear(self, nombre: str, color: str, icono: str | None, padre_id: str | None) -> dict:
        cat = {"name": nombre, "color": color}
        if icono:
            cat["icon"] = icono
        if padre_id:
            cat["parent_id"] = padre_id
        return self._pedir("POST", "/api/v1/categories", {"category": cat})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aplicar", action="store_true", help="crear de verdad (sin esto solo muestra el plan)")
    p.add_argument("--url", default=os.environ.get("SURE_URL", "http://localhost:3010"))
    a = p.parse_args()

    clave = os.environ.get("SURE_API_KEY") or getpass.getpass("Clave API de Sure (no se ve al escribir): ").strip()
    if not clave:
        sys.exit("Falta la clave API.")
    sure = Sure(a.url, clave)

    existentes = {c["name"].casefold(): c for c in sure.categorias()}
    print(f"Sure tiene {len(existentes)} categoría(s).")
    creadas = ya = 0
    avisos = []

    for nombre, color, icono, hijas in ARBOL:
        padre = existentes.get(nombre.casefold())
        if padre:
            ya += 1
            print(f"= {nombre}")
        else:
            print(f"+ {nombre}")
            if a.aplicar:
                padre = sure.crear(nombre, color, icono, None)
                existentes[nombre.casefold()] = padre
            creadas += 1
        for hija in hijas:
            actual = existentes.get(hija.casefold())
            if actual:
                ya += 1
                padre_actual = (actual.get("parent") or {}).get("name")
                if padre_actual != nombre:
                    avisos.append(f"'{hija}' ya existe pero está en '{padre_actual or 'raíz'}', no en '{nombre}'. No se cambia.")
                print(f"    = {hija}")
                continue
            print(f"    + {hija}")
            if a.aplicar:
                existentes[hija.casefold()] = sure.crear(hija, color, None, padre["id"])
            creadas += 1

    print()
    for x in avisos:
        print(f"AVISO: {x}")
    if a.aplicar:
        print(f"Listo: {creadas} creada(s), {ya} ya existían.")
    else:
        print(f"Plan: {creadas} por crear, {ya} ya existen. Ejecuta con --aplicar para crearlas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
