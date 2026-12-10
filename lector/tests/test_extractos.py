"""Pruebas del lector con textos anonimizados que imitan los estados reales."""
from datetime import date
from decimal import Decimal as D

from lector.extractos import (
    hora_desde_referencia, leer, leer_corriente_pdf, leer_tabla, leer_tarjeta_pdf, limpiar_comercio,
)

CORRIENTE = """\
                                                                               Estado de Cuenta Corriente
SR CLIENTE DE PRUEBA                                                           Numero de cuenta            1111112222
                                                                               Estado de cuenta al:     15 DE ENE DEL 2026
                                                                               Balance estado
                                                                               anterior:                  10,000.00
   Fecha       Referencia               Concepto             Cheques y cargos            Depósitos y abonos             Balance
16/12/2025   1730000000081   CONSUMO POS                                     150.00                                           9,850.00
17/12/2025   1241000000025   RETIRO ATM                                    1,000.00                                           8,850.00
23/12/2025   4524000000075   NOMINA                                                                    1,000.00               9,850.00
10/01/2026   70500001        COMISION MENSUAL                                 65.00                                           9,785.00
13/01/2026   112000004       DEVOLUCION POS                                                             933.30               10,718.30

Débitos                                 Créditos
                                                                          Balance al Corte
Cantidad                              3 Cantidad                        2 10,718.30

Valor                          1,215.00 Valor                    1,933.30
"""

TARJETA = """\
                                                                                                 Estado de Cuenta VISA
                                                                                         Número de Tarjeta                          ****-****-****9999
                                                                                         Fecha de Corte                                      20 ENE 2026
                      Fecha
 Tarjeta    Transacción     Proceso                                      Transacciones                                          Débitos          Créditos
                                       **** Saldo inicial     20261               X$                                               1,000.00
   9999     22/Dic         23/dic.     UBER*RIDES         CIUDAD EJEMPLO XY                                                                 99.41             0.00
   9999     28/Dic         29/dic.     PAGO RECIBIDO                                                                                    0.00         1,000.00
   9999     05/Ene         06/ene.     SUSCRIPCION EJEMPLO.COM             US DOLARES USA                                           1,252.75             0.00
   9999                    20/ene.     CARGO POR SEGURO                                                                               450.00               0.00
                                       **** Totales en   20261             X$                                                       1,802.16         1,000.00
    Pesos                    0                           0.00                        250.00                                           1,802.16
"""

BANCA_TXT = (
    "Fecha\tDescripción\t\tDébito\t\tCrédito\t\tBalance\n"
    '03/09/2026\tTRANSFERENCIA PROPIA\t\t"-4,000.00"\t\t\t\t""\n'
    '03/09/2026\tTRANSFERENCIA PROPIA\t\t\t\t"4,000.00"\t\t""\n'
    '03/09/2026\tTRANSFERENCIA PROPIA\t\t\t\t"4,000.00"\t\t""\n'
    '03/09/2026\tDEPOSITO VENTA\t\t\t\t"2,000.00"\t\t""\n'
    '03/09/2026\tDEPOSITO ABONO\t\t\t\t"1,500.00"\t\t""\n'
    "03/09/2026\tCOBRO IMPUESTO\t\t-74.00\t\t\t\t\"\"\n"
).encode("cp1252")


# --------------------------------------------------------- cuenta corriente
def test_corriente_lee_y_cuadra_totales():
    e = leer_corriente_pdf(CORRIENTE)
    assert e.valido, e.errores
    assert e.cuenta == "2222"
    assert (e.periodo_desde, e.periodo_hasta) == (date(2025, 12, 16), date(2026, 1, 15))
    assert e.saldo_inicial == D("10000.00") and e.saldo_final == D("10718.30")
    assert [t.monto for t in e.transacciones] == [D("-150.00"), D("-1000.00"), D("1000.00"), D("-65.00"), D("933.30")]
    assert e.transacciones[0].hora_probable == "17:30"
    assert any("totales del pie cuadran" in c for c in e.comprobaciones)


def test_corriente_detecta_linea_faltante():
    sin_linea = "\n".join(l for l in CORRIENTE.splitlines() if "RETIRO ATM" not in l)
    e = leer_corriente_pdf(sin_linea)
    assert not e.valido
    assert any("¿Falta una línea?" in x for x in e.errores)


# --------------------------------------------------------- tarjeta de crédito
def test_tarjeta_deduce_el_anio_en_el_cambio_de_anio():
    e = leer_tarjeta_pdf(TARJETA)
    assert e.valido, e.errores
    assert e.cuenta == "9999"
    fechas = [t.fecha for t in e.transacciones]
    assert fechas == [date(2025, 12, 22), date(2025, 12, 28), date(2026, 1, 5), date(2026, 1, 20)]
    assert [t.monto for t in e.transacciones] == [D("-99.41"), D("1000.00"), D("-1252.75"), D("-450.00")]
    assert e.transacciones[2].moneda_origen == "USD"
    assert e.transacciones[0].descripcion == "UBER*RIDES"
    assert e.transacciones[3].descripcion == "CARGO POR SEGURO"   # sin fecha de transacción
    assert e.saldo_final == D("1802.16")


def test_tarjeta_detecta_totales_que_no_cuadran():
    malo = TARJETA.replace("1,802.16         1,000.00", "1,900.00         1,000.00")
    e = leer_tarjeta_pdf(malo)
    assert not e.valido


# --------------------------------------------------------- TXT de la banca en línea
def test_txt_de_banca_en_linea():
    e = leer_tabla(BANCA_TXT, "txt")
    assert e.valido, e.errores
    montos = [t.monto for t in e.transacciones]
    # Todas del mismo día y sin balance: se conserva el orden del archivo.
    assert montos == [D("-4000.00"), D("4000.00"), D("4000.00"), D("2000.00"), D("1500.00"), D("-74.00")]
    assert len(e.transacciones) == 6       # las dos líneas idénticas de 4,000 se conservan
    assert any("sin balance" in a for a in e.avisos)


def test_txt_varios_dias_se_invierte():
    txt = (
        "Fecha\tDescripción\t\tDébito\t\tCrédito\t\tBalance\n"
        '02/09/2026\tB\t\t"-100.00"\t\t\t\t"1,400.00"\n'
        '01/09/2026\tA\t\t\t\t"500.00"\t\t"1,500.00"\n'
    ).encode("cp1252")
    e = leer_tabla(txt, "txt")
    assert e.valido, e.errores
    assert [t.descripcion for t in e.transacciones] == ["A", "B"]
    assert e.saldo_inicial == D("1000.00") and e.saldo_final == D("1400.00")


def test_txt_con_balance_roto():
    txt = (
        "Fecha\tDescripción\t\tDébito\t\tCrédito\t\tBalance\n"
        '02/09/2026\tB\t\t"-100.00"\t\t\t\t"800.00"\n'
        '01/09/2026\tA\t\t\t\t"500.00"\t\t"1,000.00"\n'
    ).encode("cp1252")
    e = leer_tabla(txt, "txt")
    assert not e.valido
    assert any("balance esperado 900.00" in x for x in e.errores)


def test_leer_elige_lector_por_extension():
    assert leer("estado.txt", BANCA_TXT).formato == "txt"
    assert not leer("foto.png", b"xx").valido


# --------------------------------------------------------- utilidades
def test_limpiar_comercio():
    assert limpiar_comercio("DLO*UBER*RIDES CIUDAD EJEMPLOXY") == ("UBER*RIDES", None)
    assert limpiar_comercio("FARMACIA EJEMPLO VILLA EJEMPLO XY") == ("FARMACIA EJEMPLO", None)
    assert limpiar_comercio("TIENDA EJEMPLO CENTRO CIUDAD EJEMPLO XY") == ("TIENDA EJEMPLO CENTRO", None)
    assert limpiar_comercio("disneyplus.com      disneyplus US DOLARES USA") == ("disneyplus.com disneyplus", "USD")
    assert limpiar_comercio("RESTAURANTE EJEMPLO      VILLA EJEMPLO XY") == ("RESTAURANTE EJEMPLO", None)


def test_hora_desde_referencia():
    assert hora_desde_referencia("1730000000081") == "17:30"
    assert hora_desde_referencia("822000000060") == "08:22"
    assert hora_desde_referencia("70500001") is None
    assert hora_desde_referencia("112000004") is None


# --------------------------------------------------------- servicio HTTP
def test_servidor_json_y_csv():
    from fastapi.testclient import TestClient
    from lector.servidor import app
    c = TestClient(app)
    assert c.get("/salud").json() == {"ok": True}
    r = c.post("/leer", files={"archivo": ("estado.txt", BANCA_TXT)})
    assert r.status_code == 200 and r.json()["cantidad"] == 6
    r = c.post("/leer?salida=csv", files={"archivo": ("estado.txt", BANCA_TXT)})
    assert r.status_code == 200
    assert r.text.splitlines()[0] == "date,amount,name,notes"
    malo = b"Fecha\tDescripci\xf3n\t\tD\xe9bito\t\tCr\xe9dito\t\tBalance\n99/99/2026\tX\t\t-1.00\t\t\t\t\n"
    assert c.post("/leer?salida=csv", files={"archivo": ("m.txt", malo)}).status_code == 422


# --------------------------------------------------------- reporte de movimientos (CSV UTF-16)
MOVIMIENTOS_CSV = (
    "Titular,Número de cuenta,Fecha del reporte,Balance\r\n"
    'CLIENTE DE PRUEBA,1111112222,08/12/2026,"10,718.30"\r\n'
    "\r\nMovimientos,\r\nDesde:,15/12/2025,Hasta:,08/12/2026\r\n\r\n"
    "Fecha,Descripción,Débito,Crédito,Balance,\r\n"
    "13/01/2026,DEVOLUCION POS,,933.30,0.00,\r\n"
    "10/01/2026,COMISION MENSUAL,-65.00,,0.00,\r\n"
    '23/12/2025,PAGO NOMINA,,"1,000.00",0.00,\r\n'
    '17/12/2025,RETIRO ATM,"-1,000.00",,0.00,\r\n'
    "16/12/2025,151225 UBER RIDES-*UBER RIDES,-150.00,,0.00,\r\n"
).encode("utf-16-le")


def test_movimientos_csv_utf16_con_comercio_y_fecha_de_compra():
    e = leer("movimientos.csv", MOVIMIENTOS_CSV)
    assert e.valido, e.errores
    assert e.cuenta == "2222"
    assert (e.periodo_desde, e.periodo_hasta) == (date(2025, 12, 15), date(2026, 12, 8))
    uber = e.transacciones[0]
    assert uber.descripcion == "UBER RIDES"
    assert uber.fecha == date(2025, 12, 15) and uber.fecha_proceso == date(2025, 12, 16)
    # El rango llega hasta el día del reporte: se deduce el saldo inicial.
    assert e.saldo_final == D("10718.30") and e.saldo_inicial == D("10000.00")


def test_movimientos_cuadran_con_el_estado_oficial():
    from lector.conciliar import comparar
    reporte = leer("movimientos.csv", MOVIMIENTOS_CSV)
    oficial = leer_corriente_pdf(CORRIENTE)
    r = comparar(reporte, oficial)
    assert r.cuadra, r.a_dict()
    assert r.emparejadas == 5


def test_movimientos_detecta_faltante():
    from lector.conciliar import comparar
    sin_retiro = MOVIMIENTOS_CSV.decode("utf-16-le").replace(
        '17/12/2025,RETIRO ATM,"-1,000.00",,0.00,\r\n', "").encode("utf-16-le")
    r = comparar(leer("m.csv", sin_retiro), leer_corriente_pdf(CORRIENTE))
    assert not r.cuadra
    assert [t.monto for t in r.faltan] == [D("-1000.00")]


def test_servidor_comparar():
    from fastapi.testclient import TestClient
    from lector.servidor import app
    c = TestClient(app)
    # Un "oficial" que no es un estado de cuenta → 422 con el motivo
    r = c.post("/comparar", files={"reporte": ("m.csv", MOVIMIENTOS_CSV), "oficial": ("x.png", b"no")})
    assert r.status_code == 422


# --------------------------------------------------------- reporte de movimientos de la tarjeta
TARJETA_CSV = (
    "Titular,Número de tarjeta de crédito,Tipo de producto,\r\n"
    "CLIENTE DE PRUEBA,****-9999,Tarjeta de crédito,\r\n"
    "\r\nPeríodo,\r\nDesde:,21/12/2025,Hasta:,20/01/2026\r\n\r\nMovimientos,\r\n"
    "Fecha,Referencia,Descripción,Importe XYZ,Importe USD,\r\n"
    "20/01/2026,0,CARGO POR SEGURO,-450.00,0.00,\r\n"
    "05/01/2026,50001,SUSCRIPCION EJEMPLO.COM            ,-1252.75,-20.00,\r\n"
    "28/12/2025,0,PAGO RECIBIDO            ,1000.00,0.00,\r\n"
    "22/12/2025,50002,DLO*UBER*RIDES           CIUDAD EJEMPLOAXY,-99.41,0.00,\r\n"
).encode("utf-16-le")


def test_reporte_tarjeta():
    e = leer("tarjeta.csv", TARJETA_CSV)
    assert e.valido, e.errores
    assert (e.tipo, e.cuenta) == ("tarjeta_credito", "9999")
    uber, pago, suscripcion, seguro = e.transacciones
    assert (uber.descripcion, uber.referencia, uber.monto) == ("UBER*RIDES", "50002", D("-99.41"))
    assert pago.monto == D("1000.00")
    assert (suscripcion.moneda_origen, suscripcion.monto_origen) == ("USD", D("-20.00"))
    assert "consumo en USD 20.00" in e.csv_sure()


def test_reporte_tarjeta_cuadra_con_estado():
    from lector.conciliar import comparar
    r = comparar(leer("t.csv", TARJETA_CSV), leer_tarjeta_pdf(TARJETA))
    assert r.cuadra, r.a_dict()


def test_reporte_de_500_es_rechazado():
    from lector import extractos
    cab = MOVIMIENTOS_CSV.decode("utf-16-le").split("Fecha,Descripción")[0]
    filas = "".join(f"{(i % 28) + 1:02d}/03/2026,UBER RIDES,-{i + 1}.00,,0.00,\r\n" for i in range(500))
    datos = (cab + "Fecha,Descripción,Débito,Crédito,Balance,\r\n" + filas).encode("utf-16-le")
    e = extractos.leer("m.csv", datos)
    assert not e.valido
    assert any("corta en 500" in x for x in e.errores)
