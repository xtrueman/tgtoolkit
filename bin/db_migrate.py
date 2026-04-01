#!/usr/bin/env python3
"""
Применение SQL-миграций к БД.

Поддерживаемые команды:
- --init-migrations      инициализировать таблицу sql_migrations
- --new NAME             создать новый SQL-файл миграции в sql/migrations
- --migrate              применить все непримененные миграции
- --list                 показать примененные и ожидающие миграции
- --fake FILENAME        пометить конкретную миграцию как примененную без выполнения
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pgconn


def register_migration(filename: str) -> None:
    pgconn.update("INSERT INTO sql_migrations (filename) VALUES (%s)", (filename,))


def load_applied_migrations() -> tuple[set[str], list[tuple[str, Any]]]:
    try:
        rows = pgconn.select_all("SELECT filename, applied_at FROM sql_migrations ORDER BY applied_at")
    except Exception as exc:
        print(f"Ошибка чтения таблицы sql_migrations: {exc}")
        print("Необходимо инициализировать таблицу миграций:")
        print("  bin/db_migrate.py --init-migrations")
        sys.exit(1)

    applied_set = {row["filename"] for row in rows}
    applied_list = [(row["filename"], row["applied_at"]) for row in rows]
    return applied_set, applied_list


def create_new_migration(migrations_dir: Path, raw_name: str) -> Path:
    safe_name = "".join(ch for ch in raw_name.strip() if ch.isalnum() or ch in ("-", "_")).strip("-_")
    if not safe_name:
        raise ValueError("Некорректное имя миграции")

    ts = datetime.now().strftime("%Y-%m-%d-%H%M")
    filename = f"{ts}-{safe_name}.sql"
    migrations_dir.mkdir(parents=True, exist_ok=True)
    path = migrations_dir / filename
    if path.exists():
        raise FileExistsError(f"Файл уже существует: {path}")
    path.write_text(f"-- {raw_name.strip()}\n\n", encoding="utf-8")
    return path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply database migrations",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--migrate", action="store_true", help="Apply database migrations")
    parser.add_argument("--init-migrations", action="store_true", help="Initialize sql_migrations table")
    parser.add_argument("--new", metavar="MIGRATION_NAME", help="Create empty migration file in sql/migrations")
    parser.add_argument("--fake", action="store_true", help="Mark migration as applied without executing it")
    parser.add_argument("--list", action="store_true", help="List applied and pending migrations")
    parser.add_argument("-help", action="help", help=argparse.SUPPRESS)
    parser.add_argument(
        "filename",
        nargs="?",
        help="Specific migration filename (relative to sql/migrations/)",
    )
    args = parser.parse_args()

    if not any([args.migrate, args.init_migrations, args.new, args.fake, args.list, args.filename]):
        parser.print_help()
        sys.exit(0)
    return args


def main() -> None:
    args = parse_args()

    repo = Path(__file__).resolve().parents[1]
    migrations_dir = repo / "sql" / "migrations"
    migrations_table_file = repo / "sql" / "sql_migrations.sql"

    if args.init_migrations:
        try:
            sql_content = migrations_table_file.read_text(encoding="utf-8")
            pgconn.update(sql_content)
            print("Таблица sql_migrations успешно инициализирована")
            return
        except Exception as exc:
            print(f"Ошибка инициализации таблицы sql_migrations: {exc}")
            pgconn.rollback()
            sys.exit(1)

    if args.new:
        try:
            path = create_new_migration(migrations_dir, args.new)
            print(f"Создан файл миграции: {path}")
            return
        except Exception as exc:
            print(f"Ошибка создания миграции: {exc}")
            sys.exit(1)

    needs_applied = args.list or args.migrate or args.fake or bool(args.filename)
    if needs_applied:
        applied_set, applied_list = load_applied_migrations()
    else:
        applied_set = set()
        applied_list = []

    if args.fake:
        if not args.filename:
            print("Ошибка: --fake требует указания имени файла миграции")
            sys.exit(1)
        migration_file = migrations_dir / args.filename
        if not migration_file.exists():
            print(f"Ошибка: файл миграции не найден: {migration_file}")
            sys.exit(1)
        if args.filename in applied_set:
            print(f"Миграция {args.filename} уже помечена как применённая")
            return
        try:
            register_migration(args.filename)
            print(f"Миграция {args.filename} помечена как применённая (--fake)")
            return
        except Exception as exc:
            print(f"Ошибка регистрации миграции: {exc}")
            pgconn.rollback()
            sys.exit(1)

    if args.migrate or args.filename:
        if not migrations_dir.exists():
            print(f"Директория миграций не найдена: {migrations_dir}")
            sys.exit(1)

        if args.filename:
            migration_file = migrations_dir / args.filename
            if not migration_file.exists():
                print(f"Ошибка: файл миграции не найден: {migration_file}")
                sys.exit(1)
            sql_files = [migration_file]
        else:
            sql_files = sorted(migrations_dir.glob("*.sql"))
            if not sql_files:
                print("Файлы миграций не найдены")
                return

        applied_count = 0
        for sql_file in sql_files:
            filename = sql_file.name

            if filename in applied_set:
                if args.filename:
                    print(f"Ошибка: миграция {filename} уже применена")
                    sys.exit(1)
                print(f"- {filename}: ALREADY APPLIED")
                continue

            try:
                sql_content = sql_file.read_text(encoding="utf-8")
                print(f"- {filename}: APPLYING")
                pgconn.update(sql_content)
                register_migration(filename)
                applied_count += 1
                print("  SUCCESS")
            except Exception as exc:
                print(f"  FAIL: {exc}")
                pgconn.rollback()
                sys.exit(1)

        print(f"\nПрименено миграций: {applied_count}")

    if args.list:
        if not migrations_dir.exists():
            print(f"Директория миграций не найдена: {migrations_dir}")
            sys.exit(1)

        all_files = sorted(migrations_dir.glob("*.sql"))
        pending = [f for f in all_files if f.name not in applied_set]

        print("\n=== Применённые миграции ===")
        if applied_list:
            for filename, applied_at in applied_list:
                print(f"✓ {filename}")
                print(f"  Применена: {applied_at}")
        else:
            print("(нет применённых миграций)")

        print("\n=== Ожидающие применения ===")
        if pending:
            for file in pending:
                print(f"○ {file.name}")
        else:
            print("(нет ожидающих миграций)")

        print(f"\nВсего миграций: {len(all_files)}")
        print(f"Применено: {len(applied_list)}")
        print(f"Ожидает: {len(pending)}")


if __name__ == "__main__":
    main()
