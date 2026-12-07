# Open Book Exam — Production Deployment Guide

## 1. Environment Configuration
Copy `.env.example` to `.env` (already generated locally for you) and configure:
- `HOST=0.0.0.0` (for container/cloud hosting; `127.0.0.1` for local or behind Nginx/Caddy)
- `PORT=8080`
- `EXAM_DB_PATH=/data/exam_platform.db` (persistent volume path in production)
- `ADMIN_SETUP_KEY=<strong-random-secret>`
- `GOOGLE_CLIENT_ID=<your-oauth-client-id>.apps.googleusercontent.com`
- `CORS_ALLOWED_ORIGIN=` (leave empty for strict same-origin; set exact HTTPS origin only if needed)

## Security Safeguards Built In
- PBKDF2-SHA256 (`120,000` iterations) password hashing with random per-user salts and constant-time key verification (`hmac.compare_digest`).
- Sliding-window auth brute-force rate limiter (`15` failed attempts per 60s -> `429 Too Many Requests`).
- Strict `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Opener-Policy`, `Referrer-Policy`, `Permissions-Policy`, and `Strict-Transport-Security` (behind HTTPS proxy).
- 2 MB JSON request body limit (`413`), `os.path.commonpath` traversal containment, generic 500 error masking, and HTML/inline-handler XSS hardening.

## 2. Enabling Real Google Sign-In / Sign-Up
1. Open [Google Cloud Console](https://console.cloud.google.com/) -> **APIs & Services** -> **Credentials**.
2. Create an **OAuth 2.0 Client ID** (Application type: **Web application**).
3. Add **Authorized JavaScript origins**:
   - Local testing: `http://localhost:8080` and `http://127.0.0.1:8080`
   - Production: `https://yourdomain.com`
4. Copy the **Client ID** into `.env` as `GOOGLE_CLIENT_ID=...` and restart the server.
5. The official Google Sign-In button will automatically appear in the **Gmail User** Sign Up & Sign In tabs, verified server-side against Google's token verification endpoint.

## 3. Running with Docker
```bash
docker build -t open-book-exam .
docker run -d \
  --name open-book-exam \
  -p 8080:8080 \
  --env-file .env \
  -v openbook_data:/data \
  open-book-exam
```

## 4. Running Behind HTTPS Reverse Proxy (Nginx / Caddy)
Always terminate TLS (HTTPS) in front of the app in production (required by Google OAuth for non-localhost domains):
```nginx
server {
    listen 443 ssl http2;
    server_name exams.yourdomain.com;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

## 5. Health Check
- Endpoint: `GET /api/health` -> `200 OK {"status": "ok"}`
