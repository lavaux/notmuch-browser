import { h } from "./dom.js";
import { icon } from "./icons.js";
import { api } from "./api.js";
import appIcon from "../icons/icon.svg";

const REPOSITORY = "lavaux/notmuch-browser";

// The About dialog. A native modal <dialog>: the browser keeps the focus inside, closes it
// on Escape and gives the focus back to the button that opened it.
export function createAbout() {
  const version = h("p", { class: "about-version", role: "status" });
  const library = h("dd", {});

  // Asked again at each opening: the server may have been upgraded under an open page.
  async function load() {
    if (!version.textContent) {
      version.textContent = "Reading the version…";
      library.textContent = "…";
    }
    try {
      const about = await api.about();
      version.textContent = `Version ${about.version}`;
      library.textContent = `mailpack ${about.mailpack}`;
    } catch (err) {
      version.textContent = err.message;
      library.textContent = "Unknown";
    }
  }

  const row = (term, detail) => h("div", { class: "about-row" }, h("dt", {}, term), detail);
  const el = h(
    "dialog",
    {
      class: "about",
      "aria-labelledby": "about-name",
      // The content fills the dialog box, so only a click on the backdrop has it as target.
      onclick: (event) => event.target === el && el.close(),
    },
    h(
      "div",
      { class: "about-content" },
      h("button", { class: "icon-button about-close", type: "button", "aria-label": "Close", onclick: () => el.close() }, icon("close")),
      h(
        "div",
        { class: "about-head" },
        h("img", { src: appIcon, width: 64, height: 64, alt: "" }),
        h("div", {}, h("h2", { class: "about-name", id: "about-name" }, "notmuch-browser"), version),
      ),
      h("p", { class: "about-text" }, "Search, read and tag the mail of a mailpackfs store. Your mail never leaves the computer it is on."),
      h(
        "dl",
        { class: "about-facts" },
        row("Mail library", library),
        row("GitHub", h("dd", {}, h("a", { href: `https://github.com/${REPOSITORY}`, target: "_blank", rel: "noopener noreferrer" }, REPOSITORY))),
        row("License", h("dd", {}, "MIT")),
        row("Copyright", h("dd", {}, "2026 Guilhem Lavaux")),
      ),
    ),
  );

  return {
    el,
    open() {
      if (el.open) return;
      load();
      el.showModal();
    },
  };
}
