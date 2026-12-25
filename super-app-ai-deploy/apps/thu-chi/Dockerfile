FROM python:3.11-slim

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn[standard]

COPY . /app
ENV PORT=10000
EXPOSE 10000

CMD ["sh", "-c", "uvicorn standalone:app --host 0.0.0.0 --port ${{PORT:-10000}}"]
