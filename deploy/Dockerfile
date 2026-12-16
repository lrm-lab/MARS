FROM python:3.12-slim-bookworm
WORKDIR /srv/mars
COPY requirements-coforge.txt requirements-deep6.txt ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: --no-binary=jieba -r requirements-coforge.txt -r requirements-deep6.txt \
    && python -c "import jieba.posseg, igraph" \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY requirements-postgres.txt ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: -r requirements-postgres.txt
COPY ledger/ ./ledger/
COPY web/hosted.welcome.html web/hosted.css ./web/
COPY portal/dist/index.html ./portal/dist/
COPY portal/dist/assets/*.js portal/dist/assets/*.css ./portal/dist/assets/
COPY deploy/hosted.py ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 14244
HEALTHCHECK --interval=25s --timeout=5s --start-period=10s --retries=3 CMD ["python", "hosted.py", "check"]
CMD ["python", "hosted.py"]
