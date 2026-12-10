"""Lectores de estados de cuenta de BancoXYZ.

Formatos soportados:
  - PDF de cuenta corriente/ahorro (tarjeta de débito)  → leer_corriente_pdf
  - PDF de tarjeta de crédito VISA                       → leer_tarjeta_pdf
  - TXT/CSV exportado de la banca en línea (separado por tabs)    → leer_tabla
  - Excel (.xlsx) exportado de la banca en línea (experimental)   → leer_tabla

Cada lector devuelve un Estado con las transacciones en orden cronológico y
una lista de errores. Un estado con errores NO debe importarse: el objetivo
es que falte o sobre una línea nunca pase en silencio.
"""
from __future__ import annotations

import calendar
import csv
import io
import re
import subprocess
import tempfile
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .modelo import CIUDADES, MONEDA, PAIS, SIMBOLO, Estado, Transaccion

MESES = {
    "ENE": 1, "JAN": 1, "FEB": 2, "MAR": 3, "ABR": 4, "APR": 4, "MAY": 5,
    "JUN": 6, "JUL": 7, "AGO": 8, "AUG": 8, "SEP": 9, "SET": 9, "OCT": 10,
    "NOV": 11, "DIC": 12, "DEC": 12,
}

MONTO = r"-?[\d,]+\.\d{2}"
CERO = Decimal("0.00")


# ----------------------------------------------------------------- utilidades
def dinero(texto: str | None) -> Decimal | None:
    """'1,234.56' / '"-4,000.00"' / '' → Decimal o None."""
    if texto is None:
        return None
    t = texto.strip().strip('"').replace(",", "").replace(SIMBOLO, "").strip()
    if t == "":
        return None
    try:
        return Decimal(t).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError(f"monto no válido: {texto!r}")


def mes(abrev: str) -> int:
    clave = abrev.strip(". ").upper()[:3]
    if clave not in MESES:
        raise ValueError(f"mes no reconocido: {abrev!r}")
    return MESES[clave]


def restar_un_mes_mas_un_dia(d: date) -> date:
    """15/04 → 16/03 (inicio aproximado del periodo de un estado mensual)."""
    y, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
    dia = min(d.day, calendar.monthrange(y, m)[1])
    return date.fromordinal(date(y, m, dia).toordinal() + 1)


def sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def limpiar_comercio(raw: str) -> tuple[str, str | None]:
    """Nombre legible del comercio + moneda de origen si fue en dólares.

    'TIENDA EJEMPLO CIUDAD EJEMPLO XY'                → 'TIENDA EJEMPLO'
    'DLO*UBER*RIDES CIUDAD EJEMPLOXY'                   → 'UBER*RIDES'
    'disneyplus.com      disneyplus US DOLARES USA'     → ('disneyplus.com disneyplus', 'USD')
    """
    s = re.sub(r"\s+", " ", raw).strip()
    moneda = None
    m = re.search(r"\s*US DOLARES\s*(USA)?$", s, flags=re.I)
    if m:
        moneda = "USD"
        s = s[: m.start()].strip()
    s = re.sub(r"^DLO\*", "", s, flags=re.I)
    # Ciudad + país pegados al final ("CIUDAD EJEMPLOXY", "CIUDAD EJEMPLO XY")
    for ciudad in sorted(CIUDADES, key=len, reverse=True):
        patron = rf"\s+{re.escape(ciudad)}\s*[A-Z]?\s*{re.escape(PAIS)}$"   # 'CIUDAD EJEMPLOAXY' también
        if re.search(patron, s, flags=re.I):
            s = re.sub(patron, "", s, flags=re.I)
            break
    else:
        s = re.sub(rf"\s+{re.escape(PAIS)}$", "", s)
    return s.strip(), moneda


def hora_desde_referencia(ref: str | None) -> str | None:
    """Las referencias de débito parecen empezar por HHMM (1730000000081 → 17:30).
    Es una hipótesis: se guarda como pista, sin usarla para nada definitivo."""
    if not ref or not re.fullmatch(r"\d{12,13}", ref):
        return None
    hhmm = ref[:-9]
    hh, mm = int(hhmm[:-2] or 0), int(hhmm[-2:])
    if hh < 24 and mm < 60:
        return f"{hh:02d}:{mm:02d}"
    return None


def pdf_a_texto(contenido: bytes) -> str:
    """pdftotext -layout conserva las columnas, que es lo que permite leer bien."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(contenido)
        f.flush()
        r = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", f.name, "-"],
            capture_output=True, timeout=60,
        )
    texto = r.stdout.decode("utf-8", errors="replace")
    if not texto.strip():
        raise ValueError("el PDF no tiene texto extraíble (¿es una imagen escaneada?)")
    return texto


# ------------------------------------------------- PDF de cuenta corriente
RE_FILA_CTE = re.compile(
    rf"^\s*(\d{{2}}/\d{{2}}/\d{{4}})\s+(\d+)\s+(.+?)\s{{2,}}({MONTO})\s{{2,}}({MONTO})\s*$"
)


def leer_corriente_pdf(texto: str) -> Estado:
    e = Estado(banco="BancoXYZ", tipo="corriente", formato="pdf")

    if m := re.search(r"Numero de cuenta\s+(\d+)", texto):
        e.cuenta = m.group(1)[-4:]
    if m := re.search(r"Estado de cuenta al:\s*(\d{1,2}) DE (\w{3}) DEL (\d{4})", texto, re.I):
        e.periodo_hasta = date(int(m.group(3)), mes(m.group(2)), int(m.group(1)))
        e.periodo_desde = restar_un_mes_mas_un_dia(e.periodo_hasta)
    else:
        e.errores.append("no se encontró la fecha del estado ('Estado de cuenta al:')")
    if m := re.search(rf"anterior:\s*({MONTO})", texto):
        e.saldo_inicial = dinero(m.group(1))
    else:
        e.errores.append("no se encontró el 'Balance estado anterior'")

    previo = e.saldo_inicial
    n = 0
    for num, linea in enumerate(texto.splitlines(), 1):
        if not re.match(r"^\s*\d{2}/\d{2}/\d{4}\s", linea):
            continue
        m = RE_FILA_CTE.match(linea)
        if not m:
            e.errores.append(f"línea {num} con fecha que no se pudo leer: {linea.strip()!r}")
            continue
        n += 1
        fecha = datetime.strptime(m.group(1), "%d/%m/%Y").date()
        ref, concepto = m.group(2), m.group(3).strip()
        monto_abs, balance = dinero(m.group(4)), dinero(m.group(5))
        # El signo sale del cambio de balance: no depende de la posición de la columna.
        if previo is None:
            e.errores.append(f"línea {num}: no hay balance previo para saber el signo")
            monto = -monto_abs
        else:
            delta = balance - previo
            if abs(delta) != monto_abs:
                e.errores.append(
                    f"línea {num}: el balance pasa de {previo} a {balance} ({delta:+}) "
                    f"pero el monto es {monto_abs}. ¿Falta una línea?"
                )
                monto = -monto_abs
            else:
                monto = delta
        previo = balance
        e.transacciones.append(Transaccion(
            fecha=fecha, monto=monto, descripcion=concepto, descripcion_original=concepto,
            referencia=ref, balance=balance, hora_probable=hora_desde_referencia(ref), linea=n,
        ))
    e.saldo_final = previo

    # Totales impresos al pie: cantidad y valor de débitos y créditos, balance al corte
    debs = [t for t in e.transacciones if t.monto < 0]
    creds = [t for t in e.transacciones if t.monto > 0]
    m_cant = re.search(rf"Cantidad\s+(\d+)\s+Cantidad\s+(\d+)\s+({MONTO})", texto)
    m_val = re.search(rf"Valor\s+({MONTO})\s+Valor\s+({MONTO})", texto)
    if m_cant and m_val:
        esperado = (int(m_cant.group(1)), int(m_cant.group(2)), dinero(m_val.group(1)), dinero(m_val.group(2)), dinero(m_cant.group(3)))
        obtenido = (len(debs), len(creds), -sum((t.monto for t in debs), CERO), sum((t.monto for t in creds), CERO), e.saldo_final)
        nombres = ["cantidad de débitos", "cantidad de créditos", "valor de débitos", "valor de créditos", "balance al corte"]
        for nom, a, b in zip(nombres, esperado, obtenido):
            if a != b:
                e.errores.append(f"{nom}: el banco dice {a} y se leyó {b}")
        if all(a == b for a, b in zip(esperado, obtenido)):
            e.comprobaciones.append(
                f"totales del pie cuadran: {esperado[0]} débitos por {esperado[2]}, "
                f"{esperado[1]} créditos por {esperado[3]}, balance al corte {esperado[4]}"
            )
    else:
        e.avisos.append("no se encontraron los totales del pie; solo se validó la continuidad del balance")
    if not any("balance pasa" in x for x in e.errores) and e.transacciones:
        e.comprobaciones.append("continuidad del balance correcta en todas las líneas")
    if n == 0:
        e.avisos.append("el estado no tiene movimientos")
    return e


# ------------------------------------------------- PDF de tarjeta de crédito
# Fecha de transacción opcional: los cargos del banco (seguro, emisión) solo traen fecha de proceso.
RE_FILA_TDC = re.compile(
    rf"^\s*(\d{{4}})\s+(?:(\d{{2}})/([A-Za-z]{{3}})\.?\s+)?(\d{{2}})/([A-Za-z]{{3}})\.?\s+(.+?)\s{{2,}}({MONTO})\s+({MONTO})\s*$"
)


def leer_tarjeta_pdf(texto: str) -> Estado:
    e = Estado(banco="BancoXYZ", tipo="tarjeta_credito", formato="pdf")

    if m := re.search(r"\*{4}-\*{4}-\*{4}(\d{4})", texto):
        e.cuenta = m.group(1)
    if m := re.search(r"Fecha de Corte\s+(\d{1,2}) (\w{3}) (\d{4})", texto, re.I):
        corte = date(int(m.group(3)), mes(m.group(2)), int(m.group(1)))
        e.periodo_hasta = corte
        e.periodo_desde = restar_un_mes_mas_un_dia(corte)
    else:
        e.errores.append("no se encontró la 'Fecha de Corte'")
        return e
    if m := re.search(rf"Saldo inicial\s+\S+\s+{re.escape(SIMBOLO)}\s+({MONTO})", texto):
        e.saldo_inicial = dinero(m.group(1))
    else:
        e.errores.append("no se encontró el 'Saldo inicial' en moneda local")

    def con_anio(dia: str, abrev: str) -> date:
        m_ = mes(abrev)
        # Un estado con corte en enero trae consumos de diciembre del año anterior.
        anio = corte.year - 1 if m_ > corte.month else corte.year
        return date(anio, m_, int(dia))

    n = 0
    for num, linea in enumerate(texto.splitlines(), 1):
        if not re.match(r"^\s*\d{4}\s+\d{2}/[A-Za-z]{3}", linea) or "Saldo inicial" in linea:
            continue
        m = RE_FILA_TDC.match(linea)
        if not m:
            e.errores.append(f"línea {num} de transacción que no se pudo leer: {linea.strip()!r}")
            continue
        n += 1
        tarjeta, raw = m.group(1), m.group(6).strip()
        deb, cred = dinero(m.group(7)), dinero(m.group(8))
        if deb and cred:
            e.errores.append(f"línea {num}: tiene débito y crédito a la vez")
        if not deb and not cred:
            e.errores.append(f"línea {num}: no tiene débito ni crédito")
        monto = cred - deb   # consumo → negativo; pago → positivo
        nombre, moneda = limpiar_comercio(raw)
        if e.cuenta and tarjeta != e.cuenta:
            e.avisos.append(f"línea {num}: consumo de la tarjeta {tarjeta} (adicional) en este estado")
        proceso = con_anio(m.group(4), m.group(5))
        e.transacciones.append(Transaccion(
            fecha=con_anio(m.group(2), m.group(3)) if m.group(2) else proceso, fecha_proceso=proceso,
            monto=monto, descripcion=nombre, descripcion_original=re.sub(r"\s+", " ", raw),
            moneda_origen=moneda, linea=n,
        ))

    debs = sum((-t.monto for t in e.transacciones if t.monto < 0), CERO)
    creds = sum((t.monto for t in e.transacciones if t.monto > 0), CERO)
    if e.saldo_inicial is not None:
        e.saldo_final = e.saldo_inicial + debs - creds   # en la tarjeta, saldo = lo que se debe

    if m := re.search(rf"Totales en\s+\S+\s+{re.escape(SIMBOLO)}\s+({MONTO})\s+({MONTO})", texto):
        td, tc = dinero(m.group(1)), dinero(m.group(2))
        if (td, tc) == (debs, creds):
            e.comprobaciones.append(f"totales cuadran: débitos {td}, créditos {tc}")
        else:
            e.errores.append(f"totales: el banco dice débitos {td} / créditos {tc} y se leyó {debs} / {creds}")
    else:
        e.avisos.append(f"no se encontró la línea 'Totales en … {SIMBOLO}'")

    if m := re.search(rf"^\s*Pesos\s+\d+\s+({MONTO})\s+({MONTO})\s+({MONTO})", texto, re.M):
        contado = dinero(m.group(3))
        if e.saldo_final == contado:
            e.comprobaciones.append(f"saldo inicial + débitos − créditos = pago contado ({contado})")
        else:
            e.errores.append(f"saldo calculado {e.saldo_final} ≠ pago contado del banco {contado}")
    if re.search(rf"Totales en\s+\S+\s+US\$\s+({MONTO})", texto):
        e.avisos.append("el estado tiene una sección en US$ que todavía no se procesa")
    if n == 0:
        e.avisos.append("el estado no tiene movimientos")
    return e


# ------------------------------------------- TXT/CSV o Excel de la banca en línea
# Prefijos de encabezado (sin acentos, en minúsculas) → clave interna
COLUMNAS = {"fecha": "fecha", "descripcion": "descripcion", "debito": "debito",
            "credito": "credito", "balance": "balance", "referencia": "referencia",
            f"importe {MONEDA.lower()}": "importe_local", "importe usd": "importe_usd"}


def _decodificar(contenido: bytes) -> str:
    # El CSV de "Movimientos de cuenta" de la banca en línea viene en UTF-16 sin BOM.
    if contenido[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return contenido.decode("utf-16")
    if len(contenido) >= 4 and contenido[1:2] == b"\x00" and contenido[3:4] == b"\x00":
        return contenido.decode("utf-16-le")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return contenido.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("no se pudo decodificar el archivo")


def _filas_txt(contenido: bytes) -> list[list[str]]:
    texto = _decodificar(contenido)
    primera = texto.splitlines()[0] if texto else ""
    sep = "\t" if "\t" in primera else ("," if primera.count(",") >= 3 else ";")
    return [fila for fila in csv.reader(io.StringIO(texto), delimiter=sep, quotechar='"')]


def _filas_xlsx(contenido: bytes) -> list[list[str]]:
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    filas = []
    for row in ws.iter_rows(values_only=True):
        celdas = []
        for v in row:
            if v is None:
                celdas.append("")
            elif isinstance(v, datetime):
                celdas.append(v.strftime("%d/%m/%Y"))
            elif isinstance(v, (int, float)):
                celdas.append(f"{v:.2f}")
            else:
                celdas.append(str(v))
        filas.append(celdas)
    return filas


def _filas_xls(contenido: bytes) -> list[list[str]]:
    import xlrd
    libro = xlrd.open_workbook(file_contents=contenido)
    hoja = libro.sheet_by_index(0)
    filas = []
    for r in range(hoja.nrows):
        celdas = []
        for c in hoja.row(r):
            if c.ctype == xlrd.XL_CELL_DATE:
                celdas.append(xlrd.xldate_as_datetime(c.value, libro.datemode).strftime("%d/%m/%Y"))
            elif c.ctype == xlrd.XL_CELL_NUMBER:
                celdas.append(f"{c.value:.2f}")
            else:
                celdas.append(str(c.value))
        filas.append(celdas)
    return filas


# La banca en línea devuelve como máximo 500 movimientos por reporte, sin avisar.
LIMITE_REPORTE = 500

RE_PREFIJO_FECHA = re.compile(r"^(\d{2})(\d{2})(\d{2})\s+(.+)$")


def _fecha_real(desc: str, fecha_banco: date) -> tuple[date | None, str]:
    """'290126 UBER RIDES' publicado el 30/01 → (29/01/2026, 'UBER RIDES').
    El prefijo es la fecha de la compra (DDMMAA); la columna Fecha es cuando se aplicó."""
    m = RE_PREFIJO_FECHA.match(desc)
    if not m:
        return None, desc
    try:
        d = date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None, desc
    if 0 <= (fecha_banco - d).days <= 15:
        return d, m.group(4).strip()
    return None, desc


def _nombre_comercio(texto: str) -> tuple[str, str | None]:
    t = re.sub(r"\s+", " ", texto).strip()
    # 'UBER RIDES-*UBER RIDES' → 'UBER RIDES'
    if m := re.fullmatch(r"(.+?)\s*-\s*\*\s*\1", t):
        t = m.group(1)
    return limpiar_comercio(t)


def _metadatos(filas: list[list[str]], hasta_fila: int) -> dict:
    """Encabezado del reporte 'Movimientos de cuenta': cuenta, fecha del reporte,
    balance a esa fecha y rango Desde/Hasta."""
    meta: dict = {}
    for i in range(hasta_fila):
        nombres = [sin_acentos(c).strip().lower() for c in filas[i]]
        if any(n.startswith(("numero de cuenta", "numero de tarjeta")) for n in nombres) and i + 1 < hasta_fila:
            valores = filas[i + 1]
            for j, n in enumerate(nombres):
                v = valores[j].strip() if j < len(valores) else ""
                if n.startswith("numero de cuenta") and re.fullmatch(r"\d{4,}", v):
                    meta["cuenta"] = v[-4:]
                elif n.startswith("numero de tarjeta") and (m := re.search(r"(\d{4})\s*$", v)):
                    meta["cuenta"] = m.group(1)
                    if "credito" in n:
                        meta["tipo"] = "tarjeta_credito"
                elif n.startswith("tipo de producto") and "credito" in sin_acentos(v).lower():
                    meta["tipo"] = "tarjeta_credito"
                elif n.startswith("fecha del reporte") and v:
                    meta["fecha_reporte"] = datetime.strptime(v, "%d/%m/%Y").date()
                elif n == "balance" and v:
                    meta["balance_reporte"] = dinero(v)
        else:
            fechas = re.findall(r"\d{2}/\d{2}/\d{4}", " ".join(filas[i]))
            if len(fechas) == 2 and "desde" not in meta:
                meta["desde"] = datetime.strptime(fechas[0], "%d/%m/%Y").date()
                meta["hasta"] = datetime.strptime(fechas[1], "%d/%m/%Y").date()
    return meta


def leer_tabla(contenido: bytes, formato: str) -> Estado:
    e = Estado(banco="BancoXYZ", tipo="corriente", formato=formato)
    if formato == "xls":
        filas = _filas_xls(contenido)
    elif formato == "xlsx":
        filas = _filas_xlsx(contenido)
        e.avisos.append("lector de .xlsx experimental: revisa el resultado con cuidado")
    else:
        filas = _filas_txt(contenido)

    # Encabezado: la primera fila con 'Fecha' y 'Descripción'. Las columnas se
    # ubican por nombre, porque el banco intercala columnas vacías.
    idx: dict[str, int] = {}
    inicio = None
    for i, fila in enumerate(filas[:20]):
        nombres = [sin_acentos(c).strip().lower() for c in fila]
        if "fecha" in nombres and any(n.startswith("descripcion") for n in nombres):
            for j, nom in enumerate(nombres):
                for prefijo, clave in COLUMNAS.items():
                    if nom.startswith(prefijo) and clave not in idx:
                        idx[clave] = j
            inicio = i + 1
            break
    por_importe = "importe_local" in idx   # reporte de tarjeta: una sola columna con signo
    faltan = {"fecha", "descripcion"} - set(idx)
    if not por_importe:
        faltan |= {"debito", "credito"} - set(idx)
    if inicio is None or faltan:
        e.errores.append(f"no se encontró el encabezado esperado (faltan: {', '.join(sorted(faltan)) or 'todo'})")
        return e

    def celda(fila: list[str], clave: str) -> str:
        j = idx.get(clave)
        return fila[j] if j is not None and j < len(fila) else ""

    leidas: list[Transaccion] = []
    for num, fila in enumerate(filas[inicio:], inicio + 1):
        if not any(c.strip() for c in fila):
            continue
        f = celda(fila, "fecha").strip()
        try:
            fecha = datetime.strptime(f, "%d/%m/%Y").date()
        except ValueError:
            e.errores.append(f"fila {num}: fecha no válida {f!r}")
            continue
        original = re.sub(r"\s+", " ", celda(fila, "descripcion")).strip()
        fecha_compra, resto = _fecha_real(original, fecha)
        desc, moneda = _nombre_comercio(resto)
        referencia = celda(fila, "referencia").strip() or None
        if por_importe:
            try:
                local, usd = dinero(celda(fila, "importe_local")), dinero(celda(fila, "importe_usd"))
            except ValueError as ex:
                e.errores.append(f"fila {num}: {ex}")
                continue
            if not local:
                e.errores.append(f"fila {num}: sin importe en {MONEDA} ({'US$ ' + str(usd) if usd else 'vacío'})")
                continue
            leidas.append(Transaccion(
                fecha=fecha_compra or fecha, monto=local, descripcion=desc, descripcion_original=original,
                referencia=referencia, moneda_origen="USD" if usd else moneda, monto_origen=usd or None,
            ))
            continue
        try:
            deb, cred, bal = (dinero(celda(fila, k)) for k in ("debito", "credito", "balance"))
        except ValueError as ex:
            e.errores.append(f"fila {num}: {ex}")
            continue
        tiene_d, tiene_c = bool(deb), bool(cred)
        if tiene_d and tiene_c:
            e.errores.append(f"fila {num}: tiene débito y crédito a la vez")
            continue
        if not tiene_d and not tiene_c:
            e.errores.append(f"fila {num}: no tiene débito ni crédito")
            continue
        monto = -abs(deb) if tiene_d else abs(cred)
        leidas.append(Transaccion(
            fecha=fecha_compra or fecha, fecha_proceso=fecha, monto=monto,
            descripcion=desc, descripcion_original=original, moneda_origen=moneda,
            balance=bal if bal not in (None, CERO) else None, referencia=referencia,
        ))

    # Orden cronológico. La banca en línea suele exportar del más reciente al más antiguo;
    # se decide por las fechas y, si todas son iguales, por la continuidad del balance.
    def encadena(seq: list[Transaccion]) -> bool:
        pares = [(a, b) for a, b in zip(seq, seq[1:]) if a.balance is not None and b.balance is not None]
        return bool(pares) and all(a.balance + b.monto == b.balance for a, b in pares)

    def aplicada(t: Transaccion) -> date:
        return t.fecha_proceso or t.fecha

    if leidas and aplicada(leidas[0]) > aplicada(leidas[-1]):
        leidas.reverse()
    elif leidas and aplicada(leidas[0]) == aplicada(leidas[-1]) and len(leidas) > 1:
        if not encadena(leidas) and encadena(leidas[::-1]):
            leidas.reverse()
        elif not encadena(leidas):
            e.avisos.append("todas las líneas son del mismo día y sin balance: se conserva el orden del archivo")
    for n, t in enumerate(leidas, 1):
        t.linea = n
    e.transacciones = leidas
    meta = _metadatos(filas, inicio - 1)
    if len(leidas) >= LIMITE_REPORTE:
        primera = min((aplicada(t) for t in leidas), default=None)
        e.errores.append(
            f"el reporte tiene {len(leidas)} movimientos: la banca en línea corta en {LIMITE_REPORTE} y se pierden "
            f"los más antiguos (el primero que vino es del {primera:%d/%m/%Y}). "
            "Descarga rangos más cortos, por ejemplo de dos meses"
        )
    e.cuenta = meta.get("cuenta")
    if meta.get("tipo") == "tarjeta_credito" or por_importe:
        e.tipo = "tarjeta_credito"
    if "desde" in meta:
        e.periodo_desde, e.periodo_hasta = meta["desde"], meta["hasta"]
    elif leidas:
        e.periodo_desde, e.periodo_hasta = aplicada(leidas[0]), aplicada(leidas[-1])
    if leidas and e.periodo_desde and any(not (e.periodo_desde <= aplicada(t) <= e.periodo_hasta) for t in leidas):
        e.errores.append("hay movimientos fuera del rango Desde/Hasta del reporte")

    # Continuidad del balance: solo donde el banco lo da.
    con_balance = sin_balance = 0
    for prev, act in zip(leidas, leidas[1:]):
        if prev.balance is None or act.balance is None:
            sin_balance += 1
            continue
        con_balance += 1
        esperado = prev.balance + act.monto
        if esperado != act.balance:
            e.errores.append(
                f"{act.fecha:%d/%m/%Y} {act.descripcion!r}: balance esperado {esperado}, "
                f"el banco dice {act.balance}. ¿Falta una línea?"
            )
    if con_balance and not any("balance esperado" in x for x in e.errores):
        e.comprobaciones.append(f"continuidad del balance correcta en {con_balance} línea(s)")
    if sin_balance:
        e.avisos.append(
            f"{sin_balance} línea(s) sin balance del banco: no se pudo comprobar que no falte ninguna. "
            "Compara los totales con el estado en PDF."
        )
    con_saldo = [t for t in leidas if t.balance is not None]
    if con_saldo:
        primero = con_saldo[0]
        if primero is leidas[0]:
            e.saldo_inicial = primero.balance - primero.monto
        e.saldo_final = con_saldo[-1].balance if con_saldo[-1] is leidas[-1] else None
    elif "balance_reporte" in meta and "fecha_reporte" in meta and e.periodo_hasta:
        # El reporte trae el balance del día en que se descargó. Si el rango llega
        # hasta ese día, el saldo al inicio del rango se puede deducir.
        if e.periodo_hasta >= meta["fecha_reporte"] - timedelta(days=1):
            e.saldo_final = meta["balance_reporte"]
            e.saldo_inicial = e.saldo_final - sum((t.monto for t in leidas), CERO)
            e.avisos.append(
                f"saldo inicial deducido del balance del reporte ({e.saldo_final} al "
                f"{meta['fecha_reporte']:%d/%m/%Y}): confírmalo con el estado oficial"
            )
        else:
            e.avisos.append(
                "para deducir el saldo inicial, descarga el rango hasta el día de hoy "
                f"(el reporte termina el {e.periodo_hasta:%d/%m/%Y} y se descargó el "
                f"{meta['fecha_reporte']:%d/%m/%Y})"
            )
    if not e.cuenta:
        e.avisos.append("el archivo no dice de qué cuenta es: elige la cuenta al importar")
    return e


# ------------------------------------------------------------ entrada única
def leer(nombre: str, contenido: bytes) -> Estado:
    ext = Path(nombre).suffix.lower()
    if ext == ".pdf" or contenido[:5] == b"%PDF-":
        texto = pdf_a_texto(contenido)
        if re.search(r"Estado de Cuenta (VISA|MASTERCARD)", texto, re.I) and re.search(r"Fecha de Corte", texto, re.I):
            return leer_tarjeta_pdf(texto)
        if re.search(r"Estado de Cuenta (Corriente|de Ahorro)", texto, re.I):
            return leer_corriente_pdf(texto)
        e = Estado(banco="BancoXYZ", tipo="desconocido", formato="pdf")
        if re.search(r"Titular:", texto) and re.search(r"Movimientos", texto):
            e.tipo = "tarjeta_credito" if re.search(rf"tarjeta de cr[eé]dito|Importe {re.escape(MONEDA)}", texto, re.I) else "corriente"
            e.errores.append(
                "este PDF es el REPORTE DE MOVIMIENTOS, no el estado de cuenta oficial. "
                "Para el historial usa el mismo reporte en CSV; para validar, descarga el "
                "'Estado de cuenta' del mes (el que dice 'Fecha de Corte' o 'Balance estado anterior')"
            )
        else:
            e.errores.append("PDF no reconocido como estado de BancoXYZ")
        return e
    if ext == ".xls" or contenido[:4] == b"\xd0\xcf\x11\xe0":
        return leer_tabla(contenido, "xls")
    if ext in (".xlsx", ".xlsm"):
        return leer_tabla(contenido, "xlsx")
    if ext in (".txt", ".csv", ".tsv", ""):
        return leer_tabla(contenido, "txt")
    e = Estado(banco="BancoXYZ", tipo="desconocido", formato=ext.lstrip("."))
    e.errores.append(f"formato no soportado: {ext}")
    return e
