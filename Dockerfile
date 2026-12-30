FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy project files
COPY app/ ./app/
COPY tasks/ ./tasks/
COPY alembic/ ./alembic/
COPY alembic.ini .
COPY scripts/ ./scripts/

# Run as non-root
RUN groupadd -r appuser && useradd -r -m -d /home/appuser -g appuser appuser \
    && chown -R appuser:appuser /app /home/appuser
USER appuser

# Expose port
EXPOSE 8000

# Which build this is (ENG-12): scripts/deploy.sh passes `git describe`, shown
# on the Settings page and checked after a deploy. Last, so changing it
# rebuilds only this layer.
ARG APP_BUILD=dev
ENV APP_BUILD=${APP_BUILD}

# Default command: the web app. Docker Compose sets its own commands; hosting
# platforms that run the image directly get the port they assign ($PORT) and
# the client's address and scheme from their HTTPS proxy (--proxy-headers).
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --proxy-headers --forwarded-allow-ips='*'"]
