import { Link, NavLink, Outlet } from "react-router";

export function Layout() {
  return (
    <div className="shell">
      <header className="topbar">
        <Link to="/" className="wordmark" aria-label="AI Software Development Team, home">
          <span className="wordmark-mark" aria-hidden="true" />
          AI Software Development Team
        </Link>
        <nav className="topnav" aria-label="Main">
          <NavLink to="/runs" end>
            Your projects
          </NavLink>
          <NavLink to="/new">New project</NavLink>
        </nav>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  );
}
