"""Database-level guarantee that audit log rows can't be changed or deleted.

Used by the Alembic migration and by SQLModel.metadata.create_all (tests),
so the protection exists no matter how the schema was created.
"""

from sqlalchemy import DDL, event

from app.models import AuditLog

SQLITE = [
    """CREATE TRIGGER IF NOT EXISTS auditlog_no_update BEFORE UPDATE ON auditlog
       BEGIN SELECT RAISE(ABORT, 'auditlog is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS auditlog_no_delete BEFORE DELETE ON auditlog
       BEGIN SELECT RAISE(ABORT, 'auditlog is append-only'); END""",
]

POSTGRES = [
    """CREATE OR REPLACE FUNCTION auditlog_block_change() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'auditlog is append-only'; END; $$ LANGUAGE plpgsql""",
    """DROP TRIGGER IF EXISTS auditlog_no_change ON auditlog""",
    """CREATE TRIGGER auditlog_no_change BEFORE UPDATE OR DELETE ON auditlog
       FOR EACH ROW EXECUTE FUNCTION auditlog_block_change()""",
]


def statements_for(dialect: str) -> list[str]:
    return {"sqlite": SQLITE, "postgresql": POSTGRES}.get(dialect, [])


for _sql in SQLITE:
    event.listen(AuditLog.__table__, "after_create", DDL(_sql).execute_if(dialect="sqlite"))
for _sql in POSTGRES:
    event.listen(AuditLog.__table__, "after_create", DDL(_sql).execute_if(dialect="postgresql"))
