# Notes for Claude sessions working on campy

## Keep docs/ current

`docs/` is campy's wiki: guides for hardware, live tracking, models, calibration and troubleshooting. Two of its pages are HTML, each the only source of a published copy made from it:

| Source in `docs/` | Published copy |
|---|---|
| `docs/hardware-guide.html` (the hardware guide) | https://claude.ai/artifact/1iFm1x157Wfw4rrHQf2FTk |
| `docs/chronicrecord-run-book.html` (the ChronicRecord run book: how to run a multi-day Pico bout session with fiber photometry on the Dell Pro Max Slim FCS1250) | https://claude.ai/artifact/NFxr3z2Vvpc9G7gFnK255L |

Both copies are public ("anyone with the link"), and readers see each republish at once. Below, "a published page" means either one. Edit the source in `docs/`, never the published copy alone.

**Every session does its own docs work.** No session owns the guide or the wiki. Don't send results to another session for it to write up, and don't wait for one to do it: the session that has the result or the change does all of the steps below.

- **Same PR.** A PR that changes a default, a command, a measured number or a recommendation that a page in `docs/` states also updates that page. Search `docs/` for the number or option you changed. Say in the PR description what changed in the docs, or that nothing in `docs/` needed to.
- **New results without a code change**, such as a rig test or a benchmark run, get a docs PR of their own, opened by the session that got them, even if its task was only notes or measurements.
- **Don't edit a published page's footer or history by hand.** Its version, date and newest PR ("Version N · updated D · reflects campy changes through pull request P") are `<!--docstamp:…-->` tokens in the source, filled in from dev's history when the page is published, by `tools/docstamp.py`: the version counts the PRs merged into dev that changed the page or its update notes, and the date and PR are the newest one's. So two PRs that change the same page don't conflict over its footer.
- **An update note goes in a file of its own**, not in the page's history paragraph: `docs/updates/<page>/YYYY-MM-DD-<what>.html` (e.g. `docs/updates/chronicrecord-run-book/2026-12-01-robocopy-j.html`), a sentence or a few of HTML in the page's style ("Updated 1 December 2026: …"). Publishing puts the notes, in name order, where the page's `<!--docstamp:updates-->` token is (`docs/updates/README.md`).
- **The run book follows the ChronicRecord experiment.** A PR that changes what a ChronicRecord session does or shows (`chronicrecord/`, the Pico, the panel's ChronicRecord steps or checks, the copy step, the profile or disk of its PC, the Dell Pro Max Slim FCS1250), or a new result from that PC (a session, a photometry level, a wiring check), updates `docs/chronicrecord-run-book.html` too: its open questions at the top, the step it changes, and "What hasn't been tested yet", with an update note in `docs/updates/chronicrecord-run-book/`.
- **After the user merges a PR that changed a published page's source**, republish that page from dev's file, to the same URL:
  1. `git fetch origin` (in a shallow clone, `git fetch --unshallow origin`: the stamp needs dev's history), then stamp dev's file into your scratchpad: `python3 tools/docstamp.py docs/<page>.html -o <scratchpad>/<page>.html`. It reads the page from `origin/dev`, not from your branch, and prints the footer it filled in. Never publish the unstamped file: its footer would read "Version · updated ·".
  2. Publish the stamped file with the Artifact tool, passing the page's URL as `url`.
  3. If the publish is refused because another version is live, it shows you that version and the lines that differ. Check that every line only the live page has is an older form of a line dev changed (the footer's and the notes' included). If so, apply the stamped file's lines to a copy of the live page (leave out the `<!doctype …><body>` first line and the closing `</body></html>`), confirm the result equals the stamped file, and publish it. If it is refused once more as identical content, publish it again unchanged. If the live page has something dev lacks, add it to `docs/` in a PR instead of dropping it.
- **A daily check backs this up.** A scheduled task compares each published page with dev's file, stamped as in step 1, every morning and republishes when dev is ahead, so a change isn't stranded when its session is archived before the merge. It doesn't replace the steps above.
- **Everything in `docs/`, in the published pages, and in pull request titles, descriptions, comments and commit messages is public** (the repo is public). No IP addresses, host names, user names or SSH routes. No lab, institution or backup-software names, and no internal nicknames for machines: name them by make and model, so the Windows Intel PC is the "Dell Pro Max Slim FCS1250". An experiment's name is fine, but not as a machine's: "a ChronicRecord session on the Dell Pro Max Slim FCS1250", never the experiment's name used for its PC. The pr-standards plugin holds a pull request, comment or commit message that has a name from the owner's private list. Describe trained models by their settings (crop size, filters, max stride), not by their internal names.

## Before a pull request

Run `ruff check .` from the repository's folder: it must pass (bugs only, no style; `ruff.toml` lists the checks, and CI runs it too). A finding that is intended gets `# noqa: <code> (why)` on its line, never a blanket ignore.
