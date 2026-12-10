# Lector de estados de cuenta (BancoXYZ)

🇬🇧 [Read in English](README.md)

Convierte estados de cuenta en transacciones validadas. Lo usa n8n por la red
interna (`http://lector:8000/leer`); no tiene puertos publicados.

| Formato | Qué valida |
|---|---|
| PDF cuenta corriente | Continuidad del balance línea a línea y totales del pie (cantidad y valor de débitos/créditos, balance al corte) |
| PDF tarjeta de crédito | Totales "Totales en <símbolo>" y saldo inicial + débitos − créditos = pago contado. Deduce el año (enero trae consumos de diciembre) |
| TXT/CSV de la banca en línea | Continuidad del balance donde el banco lo da (si viene vacío o 0.00 no se puede comprobar y lo avisa) |
| Reporte "Movimientos de cuenta" (CSV UTF-16 o .xls) | Trae el **comercio** y la **fecha de compra** (prefijo DDMMAA). No trae balance: se valida contra el estado oficial con `--validar-con` |
| Excel .xlsx | Experimental |

Un estado con errores **no** se convierte a CSV: que falte o sobre una línea nunca pasa en silencio.

Signo de los montos: positivo = entra dinero a la cuenta, negativo = sale.
En la tarjeta, un consumo es negativo y un pago es positivo.

## Probar a mano

```bash
mkdir -p estados        # pon aquí los PDF/TXT (la carpeta no va a GitHub)
docker compose run --rm -v "$PWD/estados:/estados:ro" --entrypoint sh lector \
  -c 'for f in /estados/*; do python -m lector "$f"; done'
```

Guardar el CSV de uno:

```bash
docker compose run --rm --user "$(id -u)" -v "$PWD/estados:/estados" lector \
  python -m lector /estados/ARCHIVO.pdf --csv /estados/ARCHIVO.csv
```

## Comprobar que un reporte de movimientos está completo

```bash
docker compose run --rm -v "$PWD/estados:/estados:ro" lector \
  python -m lector /estados/movimientos.csv --validar-con /estados/estado-abril.pdf
```

Compara, para el periodo del estado oficial, cada movimiento por fecha y monto.
Si dice CUADRA, además muestra el saldo al inicio del periodo según el banco.

## Unir todos los archivos de una cuenta

Organiza `estados/` con una carpeta por cuenta (`estados/corriente`, `estados/visa`) y:

```bash
docker compose run --rm -v "$PWD/estados:/estados" --user "$(id -u)" lector \
  python -m lector.unir /estados/corriente --desde 2026-01-01 --csv /estados/corriente.csv
```

Dice el saldo inicial para crear la cuenta en Sure, comprueba cada estado oficial
como ancla y guarda el CSV final solo si todo cuadra.

## Pruebas

```bash
cd lector && pip install -r requirements.txt pytest httpx && python -m pytest -q
```
