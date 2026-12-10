# Lector de estados de cuenta: pdftotext (poppler) + Python
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends poppler-utils tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY lector ./lector

RUN useradd --system --uid 10001 lector
USER lector

EXPOSE 8000
CMD ["uvicorn", "lector.servidor:app", "--host", "0.0.0.0", "--port", "8000"]
