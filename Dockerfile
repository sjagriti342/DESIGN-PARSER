FROM python:3.11-slim

WORKDIR /app

RUN groupadd -g 10001 saasgroup && \
    useradd -u 10001 -g saasgroup -m saasuser

COPY --chown=saasuser:saasgroup . /app

USER saasuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=10000

EXPOSE 10000

CMD ["python3", "-m", "focus_on_solving_high.web"]
