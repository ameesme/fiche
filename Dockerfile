FROM python:3.14-slim
WORKDIR /app
COPY etl etl
COPY server server
COPY web web
ENV BIND=0.0.0.0 DATA=/data INDEX=/index/index.db PYTHONDONTWRITEBYTECODE=1
EXPOSE 4747
CMD ["python", "-m", "server.app"]
