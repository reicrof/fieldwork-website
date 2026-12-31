"use strict";

// Keep the current page visible while the web server activates a new release.
// A failed request is retried; it never navigates to a browser error page.
if (["queued", "running"].includes(document.querySelector("main").dataset.updateState)) {
  const poll = async () => {
    try {
      const response = await fetch("/rickfiles/update", {
        credentials: "same-origin", cache: "no-store", redirect: "error"
      });
      if (response.ok) {
        const next = new DOMParser().parseFromString(await response.text(), "text/html");
        const state = next.querySelector("main")?.dataset.updateState;
        if (!["queued", "running"].includes(state)) {
          location.reload();
          return;
        }
        for (const id of ["update-status", "update-detail"]) {
          const value = next.getElementById(id);
          if (value) document.getElementById(id).textContent = value.textContent;
        }
      }
    } catch {
      // The restart is brief; leave the status visible and try again.
    }
    setTimeout(poll, 3000);
  };
  setTimeout(poll, 1000);
}
