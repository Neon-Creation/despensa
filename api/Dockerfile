FROM python:3.11-slim

# Dependências nativas para pyzbar/zbar + curl (usado pelo healthcheck)
RUN apt-get update && apt-get install -y \
    libzbar0 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Cache de layers: requirements primeiro
COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Código da API
COPY api/ ./api/
COPY comum.py config.py leitor_groq.py zbar_compat.py ./

# Variável para volume persistente
ENV DATABASE_PATH=/data/despensa.db

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
