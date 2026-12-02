FROM python:3.12-slim
WORKDIR /srv
# LibreOffice draws the slides as pictures (the vision check of every slide, the repair loop, the exact view in the app). Without it none of those can run.
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-impress libreoffice-writer libreoffice-calc fonts-liberation fonts-dejavu-core fonts-carlito fonts-crosextra-carlito \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV DATA_DIR=/data
VOLUME /data
EXPOSE 8001
HEALTHCHECK --interval=60s --timeout=30s CMD python -c "import sys; from app.core.slides import raster; sys.exit(0 if raster.available() else 1)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
