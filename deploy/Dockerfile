FROM python:3.12-slim-bookworm
WORKDIR /srv/mars
COPY requirements-coforge.txt ./
RUN python -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: -r requirements-coforge.txt \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY ledger/ ./ledger/
COPY web/hosted.* ./web/
COPY deploy/hosted.py ./
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 14244
HEALTHCHECK --interval=25s --timeout=5s --start-period=10s --retries=3 CMD ["python", "hosted.py", "check"]
CMD ["python", "hosted.py"]
