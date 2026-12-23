FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7

RUN pip install --no-cache-dir numpy==2.3.5 onnx==1.20.0 onnxruntime==1.23.2 pillow==12.0.0

WORKDIR /app
COPY app/ /app/
