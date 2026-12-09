/** Text written by an agent, with `backtick` spans shown as code. A lone backtick stays as it is. */
export function Prose({ text }: { text: string }) {
  // With a capture group, `split` puts the code spans at the odd places.
  const parts = text.split(/`([^`\n]+)`/);
  return (
    <span>
      {parts.map((part, index) => (index % 2 === 1 ? <code key={index}>{part}</code> : part))}
    </span>
  );
}
