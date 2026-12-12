"""
ALGO V1 - Alembic env.py
Настройка Alembic для автогенерации миграций из SQLAlchemy моделей

Все новые изменения схемы — ТОЛЬКО через:
  alembic revision --autogenerate -m "описание"
  alembic upgrade head
"""

import os
import sys
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool
from alembic import context

# Добавляем корень проекта в sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

# Миграции идут в той же UTC-сессии, что и сервис (ROADMAP #49)
from src.core.db_timezone import utc_connect_args

# Импортируем только модели, принадлежащие auth-service
from src.models import *  # noqa: F403  (Base + auth + analytics)

# this is the Alembic Config object
config = context.config

# Установка DATABASE_URL из переменной окружения
database_url = os.getenv(
    "DATABASE_URL", "postgresql://postgres:password@localhost:5432/algo_v1"
)
config.set_main_option("sqlalchemy.url", database_url)

# Настройка логирования
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Метаданные моделей для autogenerate
target_metadata = Base.metadata

# Таблицы в БД, которые не имеют ORM-моделей (служебные, из SQL-скриптов)
# Alembic не будет пытаться их удалить
_UNMANAGED_TABLES = {
    "audit_log",
    "digitization_log",
    "task_distractors",
    "task_tags",
    "topic_synonyms",
    "exam_variant_cache",
}


def include_object(obj, name, type_, reflected, compare_to):
    """Filter out unmanaged tables and their indexes/constraints."""
    if type_ == "table" and name in _UNMANAGED_TABLES:
        return False
    if type_ == "index" and getattr(obj, "table", None) is not None:
        if obj.table.name in _UNMANAGED_TABLES:
            return False
    # Ignore indexes that exist in DB but not in models (created by SQL scripts).
    # Only track indexes explicitly declared in models.
    if type_ == "index" and reflected and compare_to is None:
        return False
    return True


MIGRATION_LOCK_KEY = 7320150212  # a fixed key of the advisory lock of the migrations of this service


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=utc_connect_args(config.get_main_option("sqlalchemy.url")),
    )

    # READY1-FIX-B 13.2: two containers on one database must not fight for the DDL - one session-level advisory lock on a connection of its own
    # (outside the transaction of the migration) for the whole run; the second process waits, then finds the head and does nothing.
    with connectable.connect() as lock_connection:
        locked = lock_connection.dialect.name == "postgresql"
        if locked:
            lock_connection.exec_driver_sql("SELECT pg_advisory_lock(%d)" % MIGRATION_LOCK_KEY)
            lock_connection.commit()
        try:
            with connectable.connect() as connection:
                context.configure(
                    connection=connection,
                    target_metadata=target_metadata,
                    include_object=include_object,
                    compare_type=True,
                    compare_server_default=False,
                    render_as_batch=False,
                )

                with context.begin_transaction():
                    context.run_migrations()
        finally:
            if locked:
                lock_connection.exec_driver_sql("SELECT pg_advisory_unlock(%d)" % MIGRATION_LOCK_KEY)
                lock_connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
