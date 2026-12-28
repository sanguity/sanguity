# ghcr.io/sanguity/sanguity-updater (built and pushed beside the app image by .github/workflows/release.yml, same
# tags and platforms). It is a separate image so that Docker's command line and Compose never go into the app's image:
# the app never holds them, and only the optional one-click updater service runs this one (#1598).
# Not root by default; the compose service that uses it grants root explicitly.
FROM python:3.12-alpine
ARG VERSION=dev
RUN apk add --no-cache docker-cli docker-cli-compose
# /app made first (0755): a folder COPY --chmod creates takes the file's 0644, which nobody but root can enter
WORKDIR /app
COPY --chmod=0644 docker/updater.py /app/updater.py
ENV SANGUITY_IMAGE_VERSION=${VERSION}
LABEL org.opencontainers.image.title="Sanguity updater" \
      org.opencontainers.image.source="https://github.com/sanguity/sanguity" \
      org.opencontainers.image.version="${VERSION}"
USER 65534:65534
CMD ["python3", "-I", "/app/updater.py"]
