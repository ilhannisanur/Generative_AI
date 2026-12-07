import { Link, Outlet } from "react-router";

export function Layout() {
  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="wordmark" aria-label="AI Software Development Team, home">
          <span className="wordmark-mark" aria-hidden="true" />
          AI Software Development Team
        </Link>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}
