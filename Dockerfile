FROM python:3.12-alpine

WORKDIR /app/backend

RUN apk add --no-cache build-base libffi-dev

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt

COPY backend/app ./app
COPY backend/self_test.py ./
COPY frontend /app/frontend

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]