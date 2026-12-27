FROM python:3.13-slim
WORKDIR /app
COPY lobby lobby
RUN useradd -u 1000 lobby && mkdir /data && chown lobby /data
USER lobby
VOLUME /data
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"
CMD ["python", "-m", "lobby.server"]
