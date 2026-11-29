
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . ./frontend

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "frontend.main:app", "--host", "0.0.0.0", "--port", "8000"]
