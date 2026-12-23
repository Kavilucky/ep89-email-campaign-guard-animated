FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN pip install --no-cache-dir "psycopg[binary]==3.2.9"
COPY core.py links.py engine.py store.py adapters.py service.py ctl.py demo_source.py campaign_broken.json campaign_fixed.json ./
USER 10001
CMD ["python", "service.py"]
