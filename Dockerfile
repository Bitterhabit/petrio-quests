FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PQ_DATA=/data PQ_PORT=8000
WORKDIR /app
RUN pip install --no-cache-dir tzdata     && groupadd --system --gid 10001 petrio     && useradd --system --uid 10001 --gid petrio --home-dir /nonexistent --shell /usr/sbin/nologin petrio
COPY --chown=10001:10001 app/ /app/
USER 10001:10001
VOLUME ["/data", "/backups"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1
CMD ["python", "server.py"]
