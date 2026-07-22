-- «Legacy»-сервер флота: намеренно более грубые нарушения, чем на main,
-- чтобы отчёт по серверам различался.

ALTER SYSTEM SET password_encryption = 'md5';
ALTER SYSTEM SET log_connections = 'off';
ALTER SYSTEM SET log_disconnections = 'off';
ALTER SYSTEM SET scram_iterations = 1;   -- ниже требуемых 4096

-- Ролевая модель хуже: два лишних суперпользователя.
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'legacy_root') THEN
    CREATE ROLE legacy_root SUPERUSER LOGIN PASSWORD 'legacy_root';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'batch_admin') THEN
    CREATE ROLE batch_admin SUPERUSER LOGIN PASSWORD 'batch_admin';
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS audit_reports (
    id       serial PRIMARY KEY,
    created  timestamptz DEFAULT now(),
    payload  jsonb
);
