FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Non-root user. UID 1000 matches the default login user on Ubuntu ("ubuntu")
# and Amazon Linux ("ec2-user"), so a credentials file owned by that user with
# chmod 600 is still readable inside the container.
RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY run.py .

USER app
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=4).status == 200 else 1)"

# Exactly ONE eventlet worker: Socket.IO rooms and connection tracking live in
# process memory. Scaling out would need a message queue (Redis) first.
CMD ["gunicorn", "--worker-class", "eventlet", "--workers", "1", \
     "--bind", "0.0.0.0:5000", "--timeout", "120", "--graceful-timeout", "30", \
     "--keep-alive", "5", "run:app"]
