FROM python:3.11-slim
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml .
COPY src ./src
COPY tests ./tests
COPY configs ./configs
COPY sample_data ./sample_data
EXPOSE 8000
CMD ["python3", "-m", "coverwatch", "serve", "--seed", "--host", "0.0.0.0"]
