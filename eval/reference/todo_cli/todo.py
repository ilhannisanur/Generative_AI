"""Reference solution for the todo CLI spec."""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


def data_file() -> Path:
    return Path(os.environ.get("TODO_FILE", "todo.json"))


def load() -> dict[str, Any]:
    path = data_file()
    if not path.exists():
        return {"next_id": 1, "tasks": []}
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def save(data: dict[str, Any]) -> None:
    data_file().write_text(json.dumps(data, indent=2), encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="todo.py")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add")
    add.add_argument("text", nargs="+")
    commands.add_parser("list")
    for name in ("done", "remove"):
        commands.add_parser(name).add_argument("id", type=int)
    commands.add_parser("clear")
    args = parser.parse_args(argv)

    data = load()
    if args.command == "add":
        text = " ".join(args.text)
        task_id = data["next_id"]
        data["tasks"].append({"id": task_id, "text": text, "done": False})
        data["next_id"] = task_id + 1
        save(data)
        print(f"Added task {task_id}: {text}")
    elif args.command == "list":
        if not data["tasks"]:
            print("No tasks.")
        for task in sorted(data["tasks"], key=lambda t: t["id"]):
            mark = "x" if task["done"] else " "
            print(f"{task['id']}. [{mark}] {task['text']}")
    elif args.command in ("done", "remove"):
        if not any(task["id"] == args.id for task in data["tasks"]):
            print(f"Error: no task with id {args.id}", file=sys.stderr)
            return 1
        if args.command == "done":
            for task in data["tasks"]:
                if task["id"] == args.id:
                    task["done"] = True
            print(f"Completed task {args.id}")
        else:
            data["tasks"] = [t for t in data["tasks"] if t["id"] != args.id]
            print(f"Removed task {args.id}")
        save(data)
    else:
        remaining = [t for t in data["tasks"] if not t["done"]]
        cleared = len(data["tasks"]) - len(remaining)
        data["tasks"] = remaining
        save(data)
        print(f"Cleared {cleared} completed tasks")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
