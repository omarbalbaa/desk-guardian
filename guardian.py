#!/usr/bin/env python3
"""Desk Guardian command-line entry point."""

import argparse
import math

from guardian_arabic import ArabicGuardian
from guardian_english import EnglishGuardian


def positive_minutes(value):
    try:
        minutes = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number of minutes") from error
    if not math.isfinite(minutes) or minutes <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return minutes


def build_parser():
    parser = argparse.ArgumentParser(description="Personal desk companion")
    parser.add_argument("--port", required=True, help="e.g. COM5")
    parser.add_argument("--name", required=True, help="name to call out")
    parser.add_argument(
        "--next-break-minutes",
        required=True,
        type=positive_minutes,
        help="minutes remaining until your next break",
    )
    parser.add_argument(
        "--language",
        required=True,
        choices=("english", "arabic"),
        help="spoken message language",
    )
    parser.add_argument("--calibrate", action="store_true", help="only print distances")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    guardian_type = {
        "english": EnglishGuardian,
        "arabic": ArabicGuardian,
    }[args.language]
    guardian = guardian_type(args.port, args.name, args.next_break_minutes)
    try:
        guardian.run(args.calibrate)
    except KeyboardInterrupt:
        print("\nbye")
    finally:
        guardian.shutdown()


if __name__ == "__main__":
    main()
