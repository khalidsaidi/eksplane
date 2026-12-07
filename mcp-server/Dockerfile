FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY . .
RUN pip install ".[http]" && useradd --system --no-create-home eksplane
USER eksplane
EXPOSE 8080
CMD ["eksplane-mcp", "--http"]
