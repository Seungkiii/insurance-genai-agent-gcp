FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt ./
RUN pip install --prefix=/install -r requirements.txt

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

# pip is only needed to build; it also vendors its own older urllib3, msgpack and setuptools
RUN python -m pip uninstall -y -q pip

COPY --from=build /install /usr/local

WORKDIR /app

COPY app ./app
COPY data ./data
COPY docs ./docs
COPY README.md ./

EXPOSE 8080

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
