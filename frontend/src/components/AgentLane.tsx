import { type CSSProperties, memo, useLayoutEffect, useRef } from "react";

import type { Lane, LaneItem, ToolItem } from "../run/timeline";
import { agentName, describeTool, plural, ROLES } from "../run/wording";
import { NoteView } from "./NoteView";

// Longer output starts collapsed.
const OPEN_OUTPUT_LINES = 6;
const OPEN_OUTPUT_LENGTH = 400;
// How close to the end, in pixels, still counts as reading along.
const FOLLOW_DISTANCE = 48;

export const AgentLane = memo(function AgentLane({ lane }: { lane: Lane }) {
  const scroller = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const name = agentName(lane.agent);

  // Follows new activity, unless the user scrolled up to read something.
  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && following.current) element.scrollTop = element.scrollHeight;
  }, [lane]);

  function updateFollowing() {
    const element = scroller.current;
    if (!element) return;
    const below = element.scrollHeight - element.scrollTop - element.clientHeight;
    following.current = below < FOLLOW_DISTANCE;
  }

  return (
    <section
      className="lane"
      style={{ "--role": ROLES[lane.agent.role].color } as CSSProperties}
      aria-label={name}
    >
      <header className="lane-header">
        <h3>{name}</h3>
        <span className={lane.working ? "lane-state lane-working" : "lane-state"}>
          {lane.working ? "Working" : "Not working now"}
        </span>
      </header>
      <div
        ref={scroller}
        className="lane-body"
        role="region"
        aria-label={`Activity of ${name}`}
        tabIndex={0}
        onScroll={updateFollowing}
        // Opening details moves the end away without a scroll event. They open after the click.
        onClick={() => requestAnimationFrame(updateFollowing)}
      >
        <ol className="lane-items">
          {lane.items.map((item) => (
            <Item key={item.key} item={item} />
          ))}
        </ol>
      </div>
    </section>
  );
});

const Item = memo(function Item({ item }: { item: LaneItem }) {
  switch (item.kind) {
    case "text":
      return <li className="lane-text">{item.text.trim()}</li>;
    case "tool":
      return <Tool tool={item} />;
    case "note":
      return (
        <li>
          <NoteView note={item.note} />
        </li>
      );
  }
});

function Tool({ tool }: { tool: ToolItem }) {
  const { label, target, state, body } = describeTool(tool);
  return (
    <li className={`tool tool-${state}`}>
      <p className="tool-title">
        {label}
        {target && " "}
        {target && <code>{target}</code>}
        {state === "running" && "…"}
        {state === "interrupted" && " (not finished)"}
      </p>
      {body && <Output text={body} />}
    </li>
  );
}

function Output({ text }: { text: string }) {
  const lines = text.split("\n").length;
  if (lines <= OPEN_OUTPUT_LINES && text.length <= OPEN_OUTPUT_LENGTH) {
    return <pre className="output">{text}</pre>;
  }
  return (
    <details>
      <summary>Show details ({plural(lines, "line")})</summary>
      <pre className="output output-long" tabIndex={0}>
        {text}
      </pre>
    </details>
  );
}
