FROM python:3.14-slim
WORKDIR /app
COPY importers.py archive.py server.py ./
COPY static static
ENV BIND=0.0.0.0 DATA=/data INDEX=/index/index.db PYTHONDONTWRITEBYTECODE=1
EXPOSE 4747
CMD ["python", "server.py"]
