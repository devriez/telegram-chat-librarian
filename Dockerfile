FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY glossary/ glossary/
COPY knowledge/ knowledge/
COPY official-sources.csv ./
COPY db/migrations/ db/migrations/
CMD ["python", "-u", "telegram_collect.py", "--reply", "--embeddings"]
