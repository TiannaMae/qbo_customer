#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate

pip install -q -r requirements.txt

if [ ! -f ".env" ]; then
  echo "→ Creating .env from .env.example — fill in your credentials before running."
  cp .env.example .env
  echo ""
  echo "Generate keys with:"
  echo "  TOKEN_ENCRYPTION_KEY:  python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
  echo "  SESSION_SECRET:        python -c \"import secrets; print(secrets.token_urlsafe(32))\""
  exit 1
fi

uvicorn app.main:app --reload --port 8000
