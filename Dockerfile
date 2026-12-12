FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY back/requirements.txt back/
RUN pip install --no-cache-dir -r back/requirements.txt

COPY back back
COPY front front
COPY scripts scripts

# Valores descartables: collectstatic no abre conexiones y nada queda en la imagen.
RUN SECRET_KEY=build DATABASE_URL=postgres://build@localhost/build \
    REDIS_URL=redis://localhost python back/manage.py collectstatic --noinput

RUN useradd --system --no-create-home app

# Arranca como root solo para ajustar el volumen; start.sh baja a "app".
CMD ["sh", "scripts/start.sh"]
