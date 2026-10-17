FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y \
    gdal-bin \
    libgdal-dev \
    build-essential \
    openjdk-11-jre-headless \
    git \
    wget \
    && rm -rf /var/lib/apt/lists/*


ENV CPLUS_INCLUDE_PATH=/usr/include/gdal
ENV C_INCLUDE_PATH=/usr/include/gdal

WORKDIR /app

COPY infrastructure/requirements.txt .
RUN pip install --upgrade pip && \
    pip install setuptools wheel && \
    pip install -r requirements.txt

EXPOSE 8000 8888

CMD ["bash"]