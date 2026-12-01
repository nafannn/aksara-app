#!/usr/bin/env bash
# Demo AKSARA dari laptop: satu URL HTTPS (Cloudflare Quick Tunnel) yang menyajikan
# frontend + API dari origin yang sama. Tanpa akun, tanpa kartu, tanpa CORS.
#
#   bash scripts/demo_tunnel.sh
#
# Ctrl+C menghentikan server dan tunnel sekaligus.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${AKSARA_DEMO_PORT:-18080}"
PY="${AKSARA_PYTHON:-$ROOT/vision/.venv/Scripts/python.exe}"
LOG_DIR="$ROOT/.tmp"
mkdir -p "$LOG_DIR"
DEMO_LOG="$LOG_DIR/aksara-demo.log"
TUNNEL_LOG="$LOG_DIR/aksara-tunnel.log"

cd "$ROOT"

# Python yang dipakai harus benar-benar punya dependensi backend; kalau tidak,
# skrip gagal cepat dengan pesan jelas alih-alih menunggu 2 menit lalu bingung.
if [[ ! -x "$PY" ]]; then
  echo "python venv tidak ditemukan di $PY" >&2
  echo "jalankan: python -m venv vision/.venv lalu pasang requirements" >&2
  exit 1
fi
if ! "$PY" -c "import flask, tensorflow" >/dev/null 2>&1; then
  echo "$PY tidak bisa mengimpor flask/tensorflow" >&2
  "$PY" -c "import flask, tensorflow" 2>&1 | tail -3 >&2
  exit 1
fi
echo "python: $PY"
echo "log   : $DEMO_LOG"

echo "== 1/3 build frontend (API relatif, satu origin) =="
VITE_API_URL=/api/recognize npm --prefix frontend run build >/dev/null
echo "   selesai: frontend/dist"

echo "== 2/3 jalankan backend + frontend di port $PORT =="
AKSARA_SERVE_FRONTEND=1 \
AKSARA_PROXY_HOPS=1 \
AKSARA_PRELOAD_MODEL=1 \
AKSARA_CORS_ORIGIN="*" \
PORT="$PORT" \
  "$PY" -m backend.app >"$DEMO_LOG" 2>&1 &
SERVER_PID=$!

cleanup() {
  echo
  echo "== berhenti =="
  [[ -n "${TUNNEL_PID:-}" ]] && kill "$TUNNEL_PID" 2>/dev/null || true
  kill "$SERVER_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

for _ in $(seq 1 60); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then break; fi
  kill -0 "$SERVER_PID" 2>/dev/null || break   # proses mati: tidak perlu menunggu
  sleep 2
done
curl -fsS --max-time 5 "http://127.0.0.1:$PORT/healthz" >/dev/null || {
  echo "backend gagal start; 20 baris terakhir $DEMO_LOG:" >&2
  tail -20 "$DEMO_LOG" >&2 || true
  exit 1
}

echo "== 3/3 buka tunnel publik =="
# Tunnel bernama diambil dari config cloudflared kalau env tidak diisi, supaya
# cukup `bash scripts/demo_tunnel.sh` untuk demo sehari-hari.
CONFIG="${AKSARA_CLOUDFLARED_CONFIG:-$HOME/.cloudflared/config.yml}"
NAMED_TUNNEL="${AKSARA_TUNNEL:-}"
PUBLIC_URL="${AKSARA_PUBLIC_URL:-}"
if [[ -z "$NAMED_TUNNEL" && -f "$CONFIG" ]]; then
  NAMED_TUNNEL="$(grep -E '^tunnel:' "$CONFIG" | head -1 | sed -E 's/^tunnel:[[:space:]]*//' || true)"
  if [[ -z "$PUBLIC_URL" ]]; then
    HOST="$(grep -E '^[[:space:]]*-[[:space:]]*hostname:' "$CONFIG" | head -1 | sed -E 's/.*hostname:[[:space:]]*//' || true)"
    [[ -n "$HOST" ]] && PUBLIC_URL="https://$HOST"
  fi
fi

if [[ -n "$NAMED_TUNNEL" && -n "$PUBLIC_URL" ]]; then
  echo "   tunnel bernama: $NAMED_TUNNEL -> $PUBLIC_URL"
  cloudflared tunnel run "$NAMED_TUNNEL" >"$TUNNEL_LOG" 2>&1 &
  TUNNEL_PID=$!
  URL="$PUBLIC_URL"
else
  cloudflared tunnel --url "http://localhost:$PORT" --no-autoupdate >"$TUNNEL_LOG" 2>&1 &
  TUNNEL_PID=$!
  URL=""
  for _ in $(seq 1 40); do
    URL="$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$TUNNEL_LOG" | head -1 || true)"
    [[ -n "$URL" ]] && break
    sleep 2
  done
  if [[ -z "$URL" ]]; then
    echo "tunnel tidak memberi URL; lihat $TUNNEL_LOG" >&2
    exit 1
  fi
fi

cat <<EOF

=====================================================================
  Buka di ponsel:   $URL
  API sekaligus di: $URL/api/recognize
---------------------------------------------------------------------
  Kamera jalan karena URL-nya HTTPS (syarat getUserMedia).
  Selama sesi ini laptop harus hidup dan tidak sleep.
  Ctrl+C untuk menghentikan server dan tunnel.
=====================================================================
EOF

wait "$SERVER_PID"
