FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

RUN useradd --create-home --uid 1000 leadbeast
COPY pyproject.toml README.md alembic.ini ./
COPY src ./src
COPY alembic ./alembic
COPY packs ./packs
RUN pip install ".[runs]" && mkdir -p /app/var && chown -R leadbeast /app/var

USER leadbeast
EXPOSE 8000
COPY --chown=leadbeast docker/entrypoint.sh /entrypoint.sh
ENTRYPOINT ["sh", "/entrypoint.sh"]
CMD ["app"]
