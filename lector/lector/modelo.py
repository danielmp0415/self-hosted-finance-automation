"""Modelo común: lo que devuelve cualquier lector, sea PDF, TXT o Excel."""
from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
import os

# Datos del banco y del país: vienen del .env para no fijarlos en el código.
MONEDA = os.environ.get("LECTOR_MONEDA", "XYZ")    # código ISO de la moneda local
SIMBOLO = os.environ.get("LECTOR_SIMBOLO", "X$")   # como aparece en los PDF
PAIS = os.environ.get("LECTOR_PAIS", "XY")         # sufijo de país en el nombre del comercio
CIUDADES = [c.strip().upper() for c in
            os.environ.get("LECTOR_CIUDADES", "CIUDAD EJEMPLO,VILLA EJEMPLO").split(",") if c.strip()]


@dataclass
class Transaccion:
    fecha: date
    # Con signo, desde el punto de vista de la cuenta: + entra dinero, − sale.
    # En una tarjeta de crédito un consumo es negativo y un pago es positivo.
    monto: Decimal
    descripcion: str          # texto limpio para Sure (nombre de la transacción)
    descripcion_original: str  # tal como lo imprime el banco
    referencia: str | None = None
    balance: Decimal | None = None   # balance corrido, si el banco lo da
    fecha_proceso: date | None = None
    moneda_origen: str | None = None  # p. ej. "USD" si fue un consumo en dólares
    monto_origen: Decimal | None = None  # monto en esa moneda, si el banco lo da
    hora_probable: str | None = None  # "17:30", deducida de la referencia (sin confirmar)
    linea: int = 0                   # orden dentro del estado (para distinguir líneas idénticas)

    def a_dict(self) -> dict:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, Decimal):
                d[k] = f"{v:.2f}"
            elif isinstance(v, date):
                d[k] = v.isoformat()
        return d


@dataclass
class Estado:
    banco: str
    tipo: str                     # "corriente" | "tarjeta_credito"
    formato: str                  # "pdf" | "txt" | "xlsx"
    cuenta: str | None = None     # últimos 4 dígitos
    moneda: str = MONEDA
    periodo_desde: date | None = None
    periodo_hasta: date | None = None
    saldo_inicial: Decimal | None = None
    saldo_final: Decimal | None = None
    fecha_saldo_inicial: date | None = None   # al unir: el día antes del primer movimiento
    transacciones: list[Transaccion] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)      # impiden usar el estado
    avisos: list[str] = field(default_factory=list)       # no impiden, pero hay que mirar
    comprobaciones: list[str] = field(default_factory=list)  # lo que sí se verificó

    @property
    def valido(self) -> bool:
        return not self.errores

    def a_dict(self) -> dict:
        return {
            "banco": self.banco,
            "tipo": self.tipo,
            "formato": self.formato,
            "cuenta": self.cuenta,
            "moneda": self.moneda,
            "periodo_desde": self.periodo_desde.isoformat() if self.periodo_desde else None,
            "periodo_hasta": self.periodo_hasta.isoformat() if self.periodo_hasta else None,
            "saldo_inicial": f"{self.saldo_inicial:.2f}" if self.saldo_inicial is not None else None,
            "saldo_final": f"{self.saldo_final:.2f}" if self.saldo_final is not None else None,
            "fecha_saldo_inicial": self.fecha_saldo_inicial.isoformat() if self.fecha_saldo_inicial else None,
            "valido": self.valido,
            "errores": self.errores,
            "avisos": self.avisos,
            "comprobaciones": self.comprobaciones,
            "cantidad": len(self.transacciones),
            "transacciones": [t.a_dict() for t in self.transacciones],
        }

    def csv_sure(self) -> str:
        """CSV para el Import de Sure: fecha ISO, monto con signo (entradas positivas)."""
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["date", "amount", "name", "notes"])
        for t in self.transacciones:
            notas = [t.descripcion_original]
            if t.referencia:
                notas.append(f"ref {t.referencia}")
            if t.hora_probable:
                notas.append(f"hora {t.hora_probable}")
            if t.moneda_origen:
                extra = f" {abs(t.monto_origen):.2f}" if t.monto_origen else ""
                notas.append(f"consumo en {t.moneda_origen}{extra}")
            w.writerow([t.fecha.isoformat(), f"{t.monto:.2f}", t.descripcion, " · ".join(notas)])
        return buf.getvalue()
