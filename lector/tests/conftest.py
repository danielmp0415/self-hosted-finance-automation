# Las pruebas usan los valores ficticios por defecto, aunque el .env real esté cargado.
import os

for _v in ("LECTOR_MONEDA", "LECTOR_SIMBOLO", "LECTOR_PAIS", "LECTOR_CIUDADES"):
    os.environ.pop(_v, None)
