# Update notes for the published pages

The two pages in `docs/` that are published (`CLAUDE.md` lists them) keep their update history here, one file per change, instead of in a paragraph every pull request edits. Two pull requests that each add a file here don't conflict, where two that each added a sentence to the same paragraph did.

- `docs/updates/chronicrecord-run-book/` for `docs/chronicrecord-run-book.html`
- `docs/updates/hardware-guide/` for `docs/hardware-guide.html`

A note is a file named `YYYY-MM-DD-<what>.html` (for example `2026-12-01-robocopy-j.html`) holding a sentence or a few of HTML in the page's own style, such as `Updated 1 December 2026: robocopy copies with <code>/J</code>, not <code>/Z</code> (pull request 627).` Name it by the day of the change, US Eastern, so the notes read in date order. Write nothing in it that the page itself couldn't say: everything here is public.

When a page is published, `tools/docstamp.py` puts its notes, in name order and joined by spaces, where the page's `<!--docstamp:updates-->` token is, and fills in the footer's version, date and pull request from git: the version counts the pull requests merged into dev that changed the page or its notes since the base line (`<!--docstamp:base version=N commit=SHA-->`), and the date and pull request are the newest one's. The history written before notes moved here stays in each page as it was.

    git fetch origin
    python3 tools/docstamp.py docs/chronicrecord-run-book.html -o /path/to/stamped.html
