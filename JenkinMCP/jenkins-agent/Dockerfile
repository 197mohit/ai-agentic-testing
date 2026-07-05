FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY *.json ./

EXPOSE 8000

ENV SERVER_TRANSPORT=sse
ENV SERVER_HOST=0.0.0.0
ENV SERVER_PORT=8000

CMD ["python", "server.py"]
