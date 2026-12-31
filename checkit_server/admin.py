"""Local administrator commands. No remote admin API."""

import argparse
import os
import sqlite3

from .provider import ProviderError
from .settings import Settings, data_dir
from .storage import Store


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="CheckIt server administration")
    commands = parser.add_subparsers(dest="command", required=True)
    for verb in ("issue", "revoke"):
        commands.add_parser(verb).add_argument("label")
    commands.add_parser("purge", help="Remove expired records only")
    commands.add_parser(
        "probe",
        help="Send a small synthetic request to the configured model. May incur charges.",
    )
    args = parser.parse_args()
    try:
        if args.command == "probe":
            cfg = Settings.load()
            cfg.provider.complete("Return a short acknowledgement.", "Reply with OK.")
            print("Received a valid text response.")
            return
        db = Store(data_dir())
        if args.command == "issue":
            print(db.issue(args.label))
        elif args.command == "revoke":
            db.revoke(args.label)
            print("Access revoked.")
        else:
            print("Expired jobs removed:", db.purge())
    except ProviderError as exc:
        parser.error(exc.code)
    except sqlite3.IntegrityError:
        parser.error("Label already exists. Use a new label.")
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
