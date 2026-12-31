FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CHECKIT_BIND=0.0.0.0 CHECKIT_DATA=/var/lib/checkit
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.txt
RUN groupadd --gid 12000 review && useradd -M -u 12000 -g review -s /usr/sbin/nologin review && \
    install -m 0700 -d -o review -g review /var/lib/checkit
COPY LICENSE THIRD_PARTY.md ./
COPY checkit_server/ ./checkit_server/
USER 12000:12000
EXPOSE 8080
CMD ["python", "-m", "checkit_server"]
