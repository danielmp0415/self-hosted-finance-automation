# Bank statement reader (BancoXYZ)

🇪🇸 [Leer en español](README.es.md)

Turns bank statements into validated transactions. n8n uses it over the internal
network (`http://lector:8000/leer`); it publishes no ports.

| Format | What it validates |
|---|---|
| Checking account PDF | Running balance line by line and the footer totals (count and amount of debits/credits, closing balance) |
| Credit card PDF | The "Totales en <symbol>" totals and opening balance + debits − credits = payoff amount. Infers the year (a January statement includes December charges) |
| Online banking TXT/CSV | Running balance wherever the bank provides it (if it is empty or 0.00 it cannot be checked, and the reader says so) |
| "Account transactions" report (UTF-16 CSV or .xls) | Has the **merchant** and the **purchase date** (DDMMYY prefix). No balance: it is validated against the official statement with `--validar-con` |
| Excel .xlsx | Experimental |

A statement with errors is **not** converted to CSV: a missing or extra line never goes unnoticed.

Amount sign: positive = money into the account, negative = money out.
On a credit card, a purchase is negative and a payment is positive.

## Try it by hand

```bash
mkdir -p estados        # put the PDF/TXT files here (this folder is not committed)
docker compose run --rm -v "$PWD/estados:/estados:ro" --entrypoint sh lector \
  -c 'for f in /estados/*; do python -m lector "$f"; done'
```

Save the CSV for one file:

```bash
docker compose run --rm --user "$(id -u)" -v "$PWD/estados:/estados" lector \
  python -m lector /estados/FILE.pdf --csv /estados/FILE.csv
```

## Check that a transaction report is complete

```bash
docker compose run --rm -v "$PWD/estados:/estados:ro" lector \
  python -m lector /estados/movimientos.csv --validar-con /estados/estado-abril.pdf
```

For the official statement's period, it matches every transaction by date and amount.
If it says CUADRA (it matches), it also prints the opening balance for that period according to the bank.

## Merge all the files of one account

Organize `estados/` with one folder per account (`estados/corriente`, `estados/visa`) and run:

```bash
docker compose run --rm -v "$PWD/estados:/estados" --user "$(id -u)" lector \
  python -m lector.unir /estados/corriente --desde 2026-01-01 --csv /estados/corriente.csv
```

It prints the opening balance to use when creating the account in Sure, checks each
official statement as an anchor, and writes the final CSV only if everything matches.

## Tests

```bash
cd lector && pip install -r requirements.txt pytest httpx && python -m pytest -q
```
