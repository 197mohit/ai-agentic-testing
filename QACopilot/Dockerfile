FROM python:3.11-slim

WORKDIR /app

# git is required by repo_worker to clone and diff service repos
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ./
COPY platform/ ./platform/
COPY configs/ ./configs/
COPY templates/ ./templates/
COPY skills/ ./skills/
COPY orchestrator/ ./orchestrator/

# outputs/ and memory/ should be volume-mounted in production for persistence
RUN mkdir -p /app/outputs /app/memory /app/repos

EXPOSE 8000

# Default: start orchestrator. Override CMD to run workers instead.
# Workers: CMD ["python", "main.py", "workers", "start"]
CMD ["python", "main.py", "serve", "--host", "0.0.0.0", "--port", "8000"]
