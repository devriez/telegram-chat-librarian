FROM python:3.13-slim
WORKDIR /app
COPY requirements/requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY src/ src/
COPY db/migrations/ db/migrations/
CMD ["python", "-u", "-m", "src.librarian.telegram.telegram_collect", "--reply", "--embeddings"]
