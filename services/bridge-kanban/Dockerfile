FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
ENV KANBAN_DB=/data/kanban/kanban.db
RUN mkdir -p /data/kanban
VOLUME ["/data/kanban"]
CMD ["python", "server.py"]
