# Flowchart Assessment API

FastAPI service for authentication, assessment management, image uploads, submissions, and grading.

## Requirements

- Python 3.10+
- MongoDB 7 or compatible MongoDB service
- Gemini API key for AI evaluation
- Cloudinary account for persistent image storage (optional in local development)

## Setup

From this directory:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set `JWT_SECRET` to a random value of at least 32 characters, and configure
`GEMINI_API_KEY`, `ADMIN_EMAIL`, and `ADMIN_PASSWORD` in `.env`.
The API allows the local frontend and deployed Vercel frontend by default. Set
`FRONTEND_ORIGINS` to a comma-separated list of additional frontend origins if
you use other frontend domains.

For Cloudinary storage, set `CLOUDINARY_ENABLED=true` and provide the Cloudinary
cloud name, API key, and API secret. Leave it disabled for local MongoDB image
storage.

Create the initial admin and start the API:

```sh
python -m app.seed
uvicorn app.main:app --reload
```

Run the evaluation worker in a second terminal with the same environment:

```sh
python -m app.evaluation
```

The API is available at http://localhost:8000 and its interactive docs at
http://localhost:8000/docs.

## Tests

```sh
pytest
```
