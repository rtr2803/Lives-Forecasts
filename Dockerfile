FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=8787
EXPOSE 8787

CMD ["sh", "-c", "python -m src.terminal --host 0.0.0.0 --port ${PORT:-8787} --no-browser"]
