import { useEffect } from "react";
import { useRouteError } from "react-router";

import { usePageTitle } from "../pageTitle";

/** Shown in place of a page that broke while being drawn. */
export function ErrorPage() {
  usePageTitle("Something went wrong");
  const error = useRouteError();
  // The details are for whoever debugs this, not for the reader.
  useEffect(() => console.error(error), [error]);
  return (
    <section className="intro" role="alert">
      <h1>Something went wrong on this page.</h1>
      <p className="lede">
        Your projects are safe on the server. Reload the page, or use the links at the top.
      </p>
      <button type="button" className="button-primary" onClick={() => window.location.reload()}>
        Reload the page
      </button>
    </section>
  );
}
