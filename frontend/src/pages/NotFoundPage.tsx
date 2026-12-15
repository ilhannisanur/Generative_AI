import { Link } from "react-router";

import { usePageTitle } from "../pageTitle";

export function NotFoundPage() {
  usePageTitle("Page not found");
  return (
    <section className="intro">
      <h1>This page doesn't exist.</h1>
      <p className="lede">
        <Link to="/">Go to the start page</Link>
      </p>
    </section>
  );
}
