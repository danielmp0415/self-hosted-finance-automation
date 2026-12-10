"""Servicio HTTP interno (solo red de Docker): n8n envía un estado y recibe
las transacciones validadas.

  GET  /salud
  POST /leer            multipart: archivo=<pdf|txt|csv|xlsx>   → JSON
  POST /leer?salida=csv                                          → CSV para Sure
  POST /comparar        multipart: reporte=<csv|xls>, oficial=<pdf> → ¿cuadran?
"""
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse

from .extractos import leer
from .conciliar import comparar

MAX_BYTES = 25 * 1024 * 1024
app = FastAPI(title="Lector de estados de cuenta", docs_url=None, redoc_url=None)


@app.get("/salud")
def salud():
    return {"ok": True}


@app.post("/leer")
async def leer_estado(archivo: UploadFile = File(...), salida: str = Query("json", pattern="^(json|csv)$")):
    contenido = await archivo.read()
    if len(contenido) > MAX_BYTES:
        raise HTTPException(413, "archivo de más de 25 MB")
    try:
        estado = leer(archivo.filename or "", contenido)
    except ValueError as ex:
        return JSONResponse({"valido": False, "errores": [str(ex)]}, status_code=422)
    if salida == "csv":
        if not estado.valido:
            return JSONResponse(estado.a_dict(), status_code=422)
        return PlainTextResponse(estado.csv_sure(), media_type="text/csv; charset=utf-8")
    return estado.a_dict()


@app.post("/comparar")
async def comparar_estados(reporte: UploadFile = File(...), oficial: UploadFile = File(...)):
    r_bytes, o_bytes = await reporte.read(), await oficial.read()
    if len(r_bytes) > MAX_BYTES or len(o_bytes) > MAX_BYTES:
        raise HTTPException(413, "archivo de más de 25 MB")
    try:
        rep, ofi = leer(reporte.filename or "", r_bytes), leer(oficial.filename or "", o_bytes)
    except ValueError as ex:
        return JSONResponse({"cuadra": False, "errores": [str(ex)]}, status_code=422)
    errores = [f"reporte: {x}" for x in rep.errores] + [f"oficial: {x}" for x in ofi.errores]
    if errores:
        return JSONResponse({"cuadra": False, "errores": errores}, status_code=422)
    resultado = comparar(rep, ofi).a_dict()
    resultado["saldo_inicial_oficial"] = f"{ofi.saldo_inicial:.2f}" if ofi.saldo_inicial is not None else None
    return resultado
