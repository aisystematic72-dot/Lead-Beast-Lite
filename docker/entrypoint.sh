#!/bin/sh
# app: run migrations (as the owner role), load the source registry, start the web app.
# worker: start the job worker.
set -e
cd /app
case "$1" in
  app)
    leadbeast migrate
    leadbeast seed ${LB_SEED_SAMPLE_USERS:+--sample-users}
    exec leadbeast serve --host 0.0.0.0 --port 8000
    ;;
  worker)
    exec leadbeast worker
    ;;
  *)
    exec "$@"
    ;;
esac
