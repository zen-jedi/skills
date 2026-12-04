"""Reading-list CLI starter. Persistence is the first implementation task."""

import argparse
import json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", required=True)
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("list")
    commands.add_parser("import").add_argument("input")
    args = parser.parse_args()
    if args.operation == "list":
        print(json.dumps([]))
    # The starter accepts the import command but does not store the input yet.


if __name__ == "__main__":
    main()
