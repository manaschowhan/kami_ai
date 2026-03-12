# ⛩️ KamiAI — Dockerfile (API-only, no torch/FAISS)
FROM python:3.11-slim

WORKDIR /app

RUN pip install --upgrade pip

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE $PORT
CMD ["sh", "-c", "uvicorn interfaces.web_app:app --host 0.0.0.0 --port ${PORT:-8080}"]