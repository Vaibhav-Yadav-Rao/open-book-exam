FROM python:3.13-slim

WORKDIR /app

COPY config.py auth.py database.py exam_engine.py parsers.py server.py ./
COPY static ./static
COPY sample_formats ./sample_formats

RUN mkdir -p /data && useradd -m -u 10001 appuser && chown -R appuser:appuser /app /data
USER appuser

ENV HOST=0.0.0.0
ENV PORT=8080
ENV EXAM_DB_PATH=/data/exam_platform.db

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)" || exit 1

CMD ["python", "server.py"]
