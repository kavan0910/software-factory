# The staging replica of the pilot API. Built from a throwaway copy (plus any plant); dependencies are installed at
# build time, because at run time the container sits on an internal network with no internet.
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.9.* && useradd -m -u 10001 app
WORKDIR /srv
COPY --chown=app:app . /srv
RUN uv sync --frozen --no-dev && chown -R app:app /srv
USER app
# The container runs read-only with only /tmp writable, so the database and uploaded attachments both live there.
ENV TASKTRACKER_DATABASE_URL=sqlite:////tmp/staging.db TASKTRACKER_PASSWORD_HASH_ITERATIONS=1000 TASKTRACKER_ATTACHMENT_DIR=/tmp/attachments
EXPOSE 8000
HEALTHCHECK --interval=2s --timeout=2s --retries=30 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/openapi.json')"
CMD [".venv/bin/uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
