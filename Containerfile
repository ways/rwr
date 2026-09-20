FROM python:3.13-alpine
WORKDIR /app
RUN pip install --no-cache-dir sgp4
COPY index.html server.py ./
COPY sounds/ ./sounds/
COPY fonts/ ./fonts/
EXPOSE 8000
CMD ["python3", "server.py", "8000", "0.0.0.0"]
