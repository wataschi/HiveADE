FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
ENV MEMORY_DIR=/data/memory
VOLUME ["/data/memory"]
CMD ["python", "server.py"]
