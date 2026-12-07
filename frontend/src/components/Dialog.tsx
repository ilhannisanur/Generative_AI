import { type ReactNode, useEffect, useId, useRef } from "react";

type Props = {
  title: string;
  open: boolean;
  onClose: () => void;
  /** The content starts at the top again when this changes. */
  view?: string;
  /** Why the last attempt to send did not work. */
  failure: string | null;
  actions: ReactNode;
  children: ReactNode;
};

/** A modal window. Its content stays mounted while it is closed, so nothing typed is lost. */
export function Dialog({ title, open, onClose, view, failure, actions, children }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open) dialog.current?.close();
  }, [open]);

  return (
    <dialog ref={dialog} className="dialog" aria-labelledby={titleId} onClose={onClose}>
      <header className="dialog-header">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="button-secondary" onClick={onClose}>
          Close
        </button>
      </header>
      <div key={view} className="dialog-body">
        {children}
      </div>
      <footer className="dialog-footer">
        {failure && (
          <p className="form-failure" role="alert">
            {failure}
          </p>
        )}
        {actions}
      </footer>
    </dialog>
  );
}
