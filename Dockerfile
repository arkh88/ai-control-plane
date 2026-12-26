FROM python:3.12-slim

# Prevent Python from creating .pyc files.
ENV PYTHONDONTWRITEBYTECODE=1

# Print Python logs immediately.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Install Python dependencies.
COPY requirements.txt .

RUN pip install --no-cache-dir \
    -r requirements.txt

# Create a non-root application user.
RUN useradd --create-home --uid 10001 appuser

# Copy application source.
COPY --chown=appuser:appuser app/ ./app/


# Shared policy data: the gateway route table reads it (OPA loads
# the same file from the Compose mount).
COPY --chown=appuser:appuser policies/data.json ./policies/data.json

# The other bundle sources, so the gateway can check at startup that its
# files match AICP_EXPECTED_POLICY_REVISION (app/policy_bundle.py).
COPY --chown=appuser:appuser policies/model_access.rego ./policies/model_access.rego
COPY --chown=appuser:appuser opa/system_authz.rego ./opa/system_authz.rego

# Database migrations, run by the one-shot migrate service.
COPY --chown=appuser:appuser alembic.ini ./
COPY --chown=appuser:appuser alembic/ ./alembic/

# Run application without root privileges.
USER appuser

EXPOSE 8000

# Start the FastAPI application.
CMD ["uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000"]
