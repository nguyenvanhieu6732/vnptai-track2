FROM --platform=linux/amd64 python:3.12-slim-bookworm
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /harness
COPY harness /harness/harness
