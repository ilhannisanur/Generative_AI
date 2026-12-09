import { useEffect } from "react";

const SITE = "AI Software Development Team";

/** Names the browser tab after the page. Null leaves the site's name alone. */
export function usePageTitle(page: string | null) {
  useEffect(() => {
    document.title = page === null ? SITE : `${page} · ${SITE}`;
  }, [page]);
}
