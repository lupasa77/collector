FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements-ml.txt ./
RUN pip install --no-cache-dir -r requirements-ml.txt

COPY . .

CMD ["python", "ml_trainer.py"]
