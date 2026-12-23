# Imagen base fijada por digest (Dependabot propone las nuevas).
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Bogota

WORKDIR /app

# Versiones exactas y verificadas por hash (requirements.lock se genera desde requirements.txt).
COPY requirements.lock .
RUN pip install --require-hashes --no-deps -r requirements.lock

COPY . .

# Usuario sin privilegios; las carpetas con datos se montan como volúmenes.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/instance /app/data /app/static/generated/pages \
    && chown -R appuser:appuser /app/instance /app/data /app/static/generated
USER appuser

# Gunicorn recorta este prefijo de la URL, así Flask genera enlaces bajo /estatutos.
# BEHIND_PROXY=true confía en X-Forwarded-For/Proto: solo vale si nadie alcanza el puerto 8000
# sin pasar por el proxy (docker-compose.yml). docker-compose.qa.yml lo desactiva.
ENV APP_ENV=production \
    SCRIPT_NAME=/estatutos \
    APPLICATION_ROOT=/estatutos \
    BEHIND_PROXY=true \
    FLASK_DEBUG=false

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:8000' + os.environ.get('SCRIPT_NAME','') + '/', timeout=4)" || exit 1

# --preload: crea/migra el esquema una sola vez antes de lanzar los workers.
# timeout amplio: reprocesar el PDF del Estatuto puede tardar.
# Gunicorn solo acepta X-Forwarded-Proto de 127.0.0.1 (variable FORWARDED_ALLOW_IPS para cambiarlo):
# detrás de nginx el esquema lo resuelve ProxyFix (BEHIND_PROXY) y, sin proxy, nadie puede falsearlo.
CMD ["gunicorn", "app:app", "--preload", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "4", "--timeout", "180", "--access-logfile", "-"]
