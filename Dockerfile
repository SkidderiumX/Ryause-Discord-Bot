FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY ryause_bot ./ryause_bot

# Non-root, and the catalogue cache stays inside the container.
RUN useradd --create-home --uid 10001 bot && mkdir -p /app/data && chown -R bot /app
USER bot

CMD ["python", "-m", "ryause_bot"]
