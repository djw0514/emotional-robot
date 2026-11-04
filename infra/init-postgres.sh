#!/bin/sh
# Runs only when the official PostgreSQL entrypoint initializes an empty volume.
set -eu

# The same value is interpolated into SQLAlchemy's connection URL. Restrict its
# alphabet rather than accidentally treating URL metacharacters as credentials.
case "${ROBOT_POSTGRES_PASSWORD:-}" in
    ''|*[!A-Za-z0-9_-]*)
        echo 'ROBOT_POSTGRES_PASSWORD must use only URL-safe letters, digits, _ and -.' >&2
        exit 1
        ;;
esac
if [ "${#ROBOT_POSTGRES_PASSWORD}" -lt 32 ]; then
    echo 'ROBOT_POSTGRES_PASSWORD must contain at least 32 random URL-safe characters.' >&2
    exit 1
fi

psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" --set=ON_ERROR_STOP=1 \
    --set=app_password="$ROBOT_POSTGRES_PASSWORD" <<'SQL'
CREATE ROLE robot LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
ALTER DATABASE emotional_robot OWNER TO robot;
CREATE EXTENSION IF NOT EXISTS vector;
GRANT USAGE, CREATE ON SCHEMA public TO robot;
SQL
