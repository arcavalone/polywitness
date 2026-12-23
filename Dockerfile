FROM python:3.14-slim
ENV POLYWITNESS_CONTAINER=1 POLYWITNESS_HOME=/data
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install . && useradd -M -u 10001 observer && mkdir -p /data && chown 10001 /data
USER 10001
CMD ["polywitness","tape","run","--bind","0.0.0.0"]
