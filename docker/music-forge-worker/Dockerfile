FROM python:3.13-slim

ARG APP_UID=1000
ARG APP_GID=1000

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata procps passwd \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g "${APP_GID}" app \
    && useradd -u "${APP_UID}" -g app -m -s /usr/sbin/nologin app

WORKDIR /app
COPY pyproject.toml README.md LICENSE THIRD_PARTY_LICENSES.md CHANGELOG.md ./
COPY src ./src
RUN pip install --no-cache-dir .

ENV MUSIC_FORGE_APP_DIR=/srv/music/.music-forge
USER app
ENTRYPOINT ["music-forge"]
CMD ["--watch"]
