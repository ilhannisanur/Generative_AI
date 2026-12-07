"""Verify Claude API access end to end with one streamed, strict tool call.

Usage: uv run python -m app.llm.check_access
Exits 0 when the model called the tool with valid input, 1 otherwise.
"""

import sys

import anthropic
from anthropic.types.beta import BetaToolParam

from app.llm.client import FALLBACK_BETA, MODEL, make_client

REPORT_READY_TOOL: BetaToolParam = {
    "name": "report_ready",
    "description": "Report that you received the message and are ready to work.",
    "strict": True,
    "eager_input_streaming": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "One short sentence to the team"},
        },
        "required": ["message"],
        "additionalProperties": False,
    },
}


def main() -> int:
    client = make_client()
    try:
        with client.beta.messages.stream(
            model=MODEL,
            max_tokens=4000,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": "low"},
            tools=[REPORT_READY_TOOL],
            messages=[
                {
                    "role": "user",
                    "content": "This is a connectivity check. Call the report_ready tool once.",
                }
            ],
        ) as stream:
            for event in stream:
                if event.type == "text":
                    print(event.text, end="", flush=True)
            message = stream.get_final_message()
    except anthropic.AuthenticationError:
        print(
            "No valid Claude credentials. Run `ant auth login`, or set ANTHROPIC_API_KEY "
            "in backend/.env.",
            file=sys.stderr,
        )
        return 1

    print(f"\nmodel: {message.model}  stop_reason: {message.stop_reason}")
    usage = message.usage
    print(f"usage: input={usage.input_tokens} output={usage.output_tokens}")

    if message.stop_reason == "refusal":
        print("The request was refused.", file=sys.stderr)
        return 1
    calls = [block for block in message.content if block.type == "tool_use"]
    if len(calls) != 1 or calls[0].name != REPORT_READY_TOOL["name"]:
        print("The model did not call report_ready exactly once.", file=sys.stderr)
        return 1
    tool_input = calls[0].input
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("message"), str):
        print(f"Tool input failed validation: {tool_input!r}", file=sys.stderr)
        return 1
    print(f"report_ready: {tool_input['message']}")
    print("Claude API access works.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
