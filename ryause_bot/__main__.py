"""Entry point: ``python -m ryause_bot``.

``--check`` validates the environment and prints a report without connecting to
Discord, which is handy when a host misconfigures the variables.
"""

from __future__ import annotations

import argparse
import logging
import sys

from .config import Config, ConfigError, load_dotenv


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("discord.http").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ryause-bot", description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the configuration and exit without connecting to Discord",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="logging verbosity (default: INFO)",
    )
    args = parser.parse_args(argv)

    load_dotenv()

    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    problems = config.problems()
    if args.check:
        print("Ryause bot configuration")
        print(f"  Discord app token : {'set' if config.token else 'missing'}")
        print(f"  Supabase URL      : {config.supabase_url}")
        print(f"  Storage bucket    : {config.bucket}")
        print(f"  Official repo     : {config.official_repo}")
        print(f"  Community repo    : {config.community_repo}")
        print(f"  GitHub publishing : {'enabled' if config.github_token else 'disabled'}")
        print(f"  Staff roles       : {len(config.staff_roles)} configured")
        print(f"  Command sync      : {'guild ' + str(config.guild_id) if config.guild_id else 'global'}")
        if problems:
            print("\nWarnings")
            for item in problems:
                print(f"  - {item}")
        else:
            print("\nNo issues found.")
        return 0

    _configure_logging(args.log_level)
    for item in problems:
        logging.warning(item)

    # Imported late so ``--check`` stays fast and needs no Discord connection.
    from .bot import RyauseBot

    bot = RyauseBot(config)
    try:
        bot.run(config.token, log_handler=None)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
