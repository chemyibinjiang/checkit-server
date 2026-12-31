FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CHECKIT_BIND=0.0.0.0 CHECKIT_DATA=/var/lib/checkit
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.txt
RUN groupadd --gid 12000 review && useradd -M -u 12000 -g review -s /usr/sbin/nologin review && \
    install -m 0700 -d -o review -g review /var/lib/checkit
COPY LICENSE THIRD_PARTY.md ./
COPY checkit_server/__init__.py checkit_server/__main__.py checkit_server/admin.py \
     checkit_server/ingest.py checkit_server/parse_worker.py checkit_server/provider.py \
     checkit_server/review.py checkit_server/server.py checkit_server/settings.py \
     checkit_server/storage.py ./checkit_server/
COPY checkit_server/skill/__init__.py checkit_server/skill/duplicates.py \
     checkit_server/skill/record_inputs.py checkit_server/skill/SKILL.md ./checkit_server/skill/
COPY checkit_server/static/app.js checkit_server/static/style.css \
     checkit_server/static/index.html ./checkit_server/static/
USER 12000:12000
EXPOSE 8080
CMD ["python", "-m", "checkit_server"]
