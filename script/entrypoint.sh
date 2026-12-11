#!/bin/bash
set -e

show_help() {
  echo """
  Commands
  ---------------------------------------------------------------

  start            : start django
  worker           : start Celery worker
  start_asgi       : use daphne -b ASGI_IP:WSGI_PORT -p SERVER_PORT  ASGI_APPLICATION
  start_wsgi       : use gunicorn -b WSGI_IP:WSGI_PORT -w WSGI_WORKERS --threads WSGI_THREADS WSGI_APPLICATION
  manage           : run django manage.py
  eval             : eval shell command
  bash             : run bash
  init             : initialize database
  """
}

init(){
  echo "Preparing grievance social protection migrations..."
  python manage.py makemigrations grievance_social_protection
  echo "Migrating..."
  python manage.py migrate
  export SCHEDULER_AUTOSTART=True
  echo "Running fixture loading script..."
  bash ../script/load_fixture.sh
  echo "Seeding grievance social protection..."
  python manage.py seed_grievances
}

web_db_timeout(){
  export DB_STATEMENT_TIMEOUT="${WEB_DB_STATEMENT_TIMEOUT:-}"
}

#export PYTHONPATH="/opt/app:$PYTHONPATH"
if [ -z "$DJANGO_SETTINGS_MODULE" ]; then
  export DJANGO_SETTINGS_MODULE=openIMIS.settings
fi

case "$1" in
  "dev" )
    echo "Starting Django with openimis-dev.json..."
    OPENIMIS_CONF=../openimis-dev.json python server.py
  ;;
  "debug" )
    echo "Starting Django with openimis-dev.json..."
    OPENIMIS_CONF=../openimis-dev.json python -m debugpy --listen 0.0.0.0:5678 --wait-for-client manage.py runserver 0.0.0.0:8000 --noreload --nothreading
  ;;
  "start" )
    echo "Starting Django..."
    web_db_timeout
    python server.py
  ;;
  "start_asgi" )
    echo "Starting Django ASGI..."
    def_ip='0.0.0.0'
    def_port='8000'
    def_app='openIMIS.asgi:application'

    SERVER_IP="${ASGI_IP:-$def_ip}"
    SERVER_PORT="${ASGI_PORT:-$def_port}"
    SERVER_APPLICATION="${ASGI_APPLICATION:-$def_app}"

    daphne -b "$SERVER_IP" -p "$SERVER_PORT" "$SERVER_APPLICATION"
  ;;
  "init" )
    init
    exit 0
  ;;
  "start_wsgi" )
    echo "Starting Django WSGI..."
    def_ip='0.0.0.0'
    def_port='8000'
    def_app='openIMIS.wsgi'

    SERVER_IP="${WSGI_IP:-$def_ip}"
    SERVER_PORT="${WSGI_PORT:-$def_port}"
    SERVER_APPLICATION="${WSGI_APPLICATION:-$def_app}"
    SERVER_WORKERS="${WSGI_WORKERS:-4}"

    web_db_timeout
    access_log=()
    if [ -n "$WSGI_ACCESS_LOG" ]; then
      access_log=(--access-logfile "$WSGI_ACCESS_LOG"
                  --access-logformat '%({x-real-ip}i)s "%(r)s" %(s)s %(b)s %(M)sms')
    fi
    gunicorn -b "$SERVER_IP:$SERVER_PORT" -w "$SERVER_WORKERS" --threads "${WSGI_THREADS:-4}" \
      --timeout "${WSGI_TIMEOUT:-120}" --graceful-timeout 30 \
      --max-requests "${WSGI_MAX_REQUESTS:-500}" --max-requests-jitter 50 \
      "${access_log[@]}" "$SERVER_APPLICATION"
  ;;
  "worker" )
    echo "Starting Celery with url ${CELERY_BROKER_URL} ${DB_NAME}..."
    echo "Settings module: $DJANGO_SETTINGS_MODULE"
    celery -A openIMIS worker --loglevel=DEBUG
  ;;
  "manage" )
    ./manage.py "${@:2}"
  ;;
  "eval" )
    eval "${@:2}"
  ;;
  "bash" )
    bash
  ;;
  * )
    show_help
  ;;
esac
