FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scraper.py chunker.py uploader.py ask.py main.py ./

ENTRYPOINT ["python"]
CMD ["main.py"]
