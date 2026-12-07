# Todo CLI

## Idea

A command line todo list manager. I want to add tasks, list them, mark them as done, remove them, and clear out the finished ones. Tasks are saved to a JSON file so they are still there the next time I run the program.

## Constraints

- Python 3.12, standard library only.
- The program is a single script `todo.py` at the workspace root, run as `python todo.py <command> [arguments]`.
- Tasks are stored as JSON in the file named by the environment variable `TODO_FILE`. When it is not set, use `todo.json` in the current directory. A missing file means an empty list.
- Commands and their exact output on stdout (exit code 0):
  - `add <text>` adds a task and prints `Added task <id>: <text>`. The text is all remaining arguments joined by single spaces. Ids are integers starting at 1, always one more than the highest id ever given, and never reused, even after a task is removed.
  - `list` prints one line per task, ordered by id: `<id>. [ ] <text>` for an open task and `<id>. [x] <text>` for a done one. With no tasks it prints `No tasks.`
  - `done <id>` marks the task done and prints `Completed task <id>`.
  - `remove <id>` deletes the task and prints `Removed task <id>`.
  - `clear` deletes every done task and prints `Cleared <n> completed tasks`, where `<n>` is how many were deleted.
- When `done` or `remove` gets an id that does not exist, print `Error: no task with id <id>` to stderr and exit with code 1. A missing or malformed argument or an unknown command exits with a non-zero code.
