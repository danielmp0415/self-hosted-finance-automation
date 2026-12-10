from datetime import date
from decimal import Decimal as D

from lector.extractos import leer, leer_corriente_pdf, leer_tarjeta_pdf
from lector.unir import unir

from test_extractos import CORRIENTE, TARJETA

CAB = (
    "Titular,Número de cuenta,Fecha del reporte,Balance\r\n"
    'CLIENTE,1111112222,08/12/2026,"10,718.30"\r\n\r\nMovimientos,\r\n'
)
COLS = "Fecha,Descripción,Débito,Crédito,Balance,\r\n"


def reporte(desde, hasta, filas):
    return leer("m.csv", (CAB + f"Desde:,{desde},Hasta:,{hasta}\r\n\r\n" + COLS + "".join(filas)).encode("utf-16-le"))


# Dos reportes que se solapan el 23/12 (la nómina aparece en los dos).
A = reporte("15/12/2025", "23/12/2025", [
    '23/12/2025,PAGO NOMINA,,"1,000.00",0.00,\r\n',
    '17/12/2025,RETIRO ATM,"-1,000.00",,0.00,\r\n',
    "16/12/2025,151225 UBER RIDES,-75.00,,0.00,\r\n",
    "16/12/2025,151225 UBER RIDES,-75.00,,0.00,\r\n",      # dos viajes iguales, reales
])
B = reporte("23/12/2025", "08/12/2026", [
    "13/01/2026,DEVOLUCION POS,,933.30,0.00,\r\n",
    "10/01/2026,COMISION MENSUAL,-65.00,,0.00,\r\n",
    '23/12/2025,PAGO NOMINA,,"1,000.00",0.00,\r\n',
])
OFICIAL = leer_corriente_pdf(CORRIENTE.replace(
    "16/12/2025   1730000000081   CONSUMO POS                                     150.00                                           9,850.00",
    "16/12/2025   1730000000081   CONSUMO POS                                      75.00                                           9,925.00\n"
    "16/12/2025   1730000000082   CONSUMO POS                                      75.00                                           9,850.00",
).replace("Cantidad                              3 Cantidad", "Cantidad                              4 Cantidad"))


def test_corriente_une_sin_duplicar_y_cuadra_con_el_ancla():
    assert OFICIAL.valido, OFICIAL.errores
    r = unir([B, A, OFICIAL])
    assert r.valido, r.errores
    assert len(r.transacciones) == 6          # nómina una vez, los dos Uber iguales se conservan
    assert any("ancla" in c for c in r.comprobaciones)
    assert r.saldo_inicial == D("10000.00") and r.saldo_final == D("10718.30")


def test_corriente_desde_enero():
    r = unir([A, B, OFICIAL], desde=date(2026, 1, 1))
    assert r.valido, r.errores
    assert [t.monto for t in r.transacciones] == [D("-65.00"), D("933.30")]
    assert r.saldo_inicial == D("9850.00")
    assert r.fecha_saldo_inicial == date(2026, 1, 9)


def test_corriente_detecta_hueco_y_ancla_rota():
    sin_retiro = reporte("15/12/2025", "20/12/2025", ["16/12/2025,151225 UBER RIDES,-75.00,,0.00,\r\n"])
    r = unir([sin_retiro, B, OFICIAL])
    assert not r.valido
    assert any("hueco" in x for x in r.errores)
    assert any("NO cuadra" in x for x in r.errores)


def test_tarjeta_estados_mas_cola_del_reporte():
    tdc = leer_tarjeta_pdf(TARJETA)
    cola = leer("t.csv", (
        "Titular,Número de tarjeta de crédito,Tipo de producto,\r\n"
        "CLIENTE,****-9999,Tarjeta de crédito,\r\n\r\nPeríodo,\r\nDesde:,15/01/2026,Hasta:,30/01/2026\r\n\r\n"
        "Movimientos,\r\nFecha,Referencia,Descripción,Importe XYZ,Importe USD,\r\n"
        "25/01/2026,111111,DLO*UBER*RIDES CIUDAD EJEMPLO XY,-200.00,0.00,\r\n"
        "20/01/2026,0,CARGO POR SEGURO,-450.00,0.00,\r\n"
    ).encode("utf-16-le"))
    r = unir([tdc, cola], desde=date(2026, 1, 1))
    assert r.valido, r.errores
    assert [t.monto for t in r.transacciones] == [D("-1252.75"), D("-450.00"), D("-200.00")]
    # Deuda al 31/12: 1,000 inicial + 99.41 (Uber) − 1,000 (pago) = 99.41
    assert r.saldo_inicial == D("99.41")
    assert r.saldo_final == D("2002.16")


def test_tarjeta_detecta_mes_faltante():
    a = leer_tarjeta_pdf(TARJETA)
    b = leer_tarjeta_pdf(TARJETA.replace("20 ENE 2026", "20 MAR 2026").replace("1,000.00\n", "5,000.00\n", 1))
    r = unir([a, b])
    assert not r.valido


def test_expandir_carpeta(tmp_path):
    from lector.unir import expandir
    (tmp_path / "a.csv").write_text("x")
    (tmp_path / "a.csv:Zone.Identifier").write_text("x")
    (tmp_path / "sub").mkdir()
    assert [p.name for p in expandir([str(tmp_path)])] == ["a.csv"]
    assert [p.name for p in expandir([str(tmp_path / "*.csv")])] == ["a.csv"]


def test_tarjeta_reportes_solapados_no_duplican():
    tdc = leer_tarjeta_pdf(TARJETA)
    cab = ("Titular,Número de tarjeta de crédito,Tipo de producto,\r\n"
           "CLIENTE,****-9999,Tarjeta de crédito,\r\n\r\nPeríodo,\r\n")
    cols = "Movimientos,\r\nFecha,Referencia,Descripción,Importe XYZ,Importe USD,\r\n"
    enero = leer("ene.csv", (cab + "Desde:,01/01/2026,Hasta:,31/01/2026\r\n\r\n" + cols +
                             "25/01/2026,111111,UBER,-200.00,0.00,\r\n").encode("utf-16-le"))
    parcial = leer("ene2.csv", (cab + "Desde:,20/01/2026,Hasta:,31/01/2026\r\n\r\n" + cols +
                                "25/01/2026,111111,UBER,-200.00,0.00,\r\n").encode("utf-16-le"))
    r = unir([tdc, enero, parcial], desde=date(2026, 1, 1))
    assert r.valido, r.errores
    assert [t.monto for t in r.transacciones].count(D("-200.00")) == 1
