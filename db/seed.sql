-- Сид «управляемой» СУБД для PoC: намеренно с нарушениями стандарта,
-- чтобы parser их обнаружил, а executor предложил ремедиацию.

-- Намеренно небезопасные настройки (parser снимет их из pg_settings).
ALTER SYSTEM SET password_encryption = 'md5';
ALTER SYSTEM SET log_connections = 'off';
ALTER SYSTEM SET log_disconnections = 'off';
-- ssl оставляем off по умолчанию (без сертификатов в контейнере).

-- Ролевая модель с нарушением: лишний суперпользователь app_admin.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_admin') THEN
    CREATE ROLE app_admin SUPERUSER LOGIN PASSWORD 'app_admin';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_ro') THEN
    CREATE ROLE app_ro LOGIN PASSWORD 'app_ro';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'reporting') THEN
    CREATE ROLE reporting LOGIN PASSWORD 'reporting';
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS audit_reports (
    id       serial PRIMARY KEY,
    job_id   text UNIQUE,            -- один отчёт на job; notifier делает upsert
    created  timestamptz DEFAULT now(),
    payload  jsonb
);
