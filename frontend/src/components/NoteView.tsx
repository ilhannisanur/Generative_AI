import type { Note } from "../run/wording";

export function NoteView({ note }: { note: Note }) {
  return (
    <div className={`note note-${note.tone}`}>
      <p className="note-title">{note.text}</p>
      {note.details.map((line, index) => (
        <p key={index} className="note-detail">
          {line}
        </p>
      ))}
    </div>
  );
}
