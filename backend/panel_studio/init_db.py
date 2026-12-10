import argparse
from pathlib import Path

from .database import database_path, initialize_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize the AI Panel Studio SQLite database.")
    parser.add_argument("--db", type=Path, default=database_path(), help="SQLite database path.")
    parser.add_argument("--no-seed", action="store_true", help="Initialize the schema without adding preset drafts.")
    arguments = parser.parse_args()
    initialize_database(arguments.db, seed=not arguments.no_seed)
    print("SQLite initialization completed.")


if __name__ == "__main__":
    main()
