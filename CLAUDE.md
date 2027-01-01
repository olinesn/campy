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

## Naive-reader check for beginner pages

A PR that changes what a beginner reads or does step by step gets this check before it is marked ready: `README.md`, `docs/getting-started.md`, `docs/install.md`, any page the guide sends a beginner to for a step, the example configs in `configs/` that the guide tells them to copy, and the messages campy prints on a first run. It is a cheap stand-in: it doesn't replace a real first run on a fresh computer.

1. **A helper agent reads the pages as a named persona and edits nothing** (Sonnet 5.5 at High). Pick the persona the change is for, e.g. "a new lab member on Windows 11 who has never used a terminal, conda, git or Python, has never set up the hardware, does exactly what the text says and knows nothing it doesn't say." It walks the guide step by step to the end result, and follows any page the guide sends it to for a step it must do.
   - **The first pass walks each changed page whole**, not only the sections the PR changes; start it as you begin, in the background, so its findings land in the first commit. Later passes may read only what changed. A CANT-DO or BLOCKS it finds elsewhere on the page is part of the fix: fix it, don't leave it for a question.
2. **Each finding gives `file:line`, a quote under 15 words, a kind and a severity.**
   - Kinds: TERM (used before it is explained), CANT-DO (can't be done as written), JUMP (assumes knowledge), DISAGREE (two pages differ). CANT-DO examples: Miniforge Prompt is cmd.exe, so `~` and `cp` fail there; a `/` path on Windows; a button the text names that doesn't exist.
   - Severities: BLOCKS, CONFUSES, MINOR. The report ends with a "what works, don't change" list.
3. **The session checks every finding** against the page, the code and the live links. Open links in a browser, not only with curl: a vendor page can answer curl and still be dead. Drop a wrong finding with its reason, and fix BLOCKS first.
4. **The PR's "Checks run" says "read-checked, not run"**, never "works as written", and gives the branch and commit that the line numbers refer to. Its "Not checked" names any part of the page no pass walked.

Pages read on GitHub show `dev`, the default branch, so a docs fix reaches readers there when it merges; code and config fixes, and the docs inside a `git clone -b master` copy, reach beginners only with a release. Say which applies in the PR.

## Before a pull request

Run `ruff check .` from the repository's folder: it must pass (bugs only, no style; `ruff.toml` lists the checks, and CI runs it too). A finding that is intended gets `# noqa: <code> (why)` on its line, never a blanket ignore.

The red team attacks a change with the skill `conductor:pass`. `.claude/pass-files.txt` lists, by area, the files whose faults can go unnoticed.

A tool that judges a recording is held to something other than the recording. Before writing one, list every file that says what it should have been, apart from what is being judged (for the cameras: `campy/triggercheck.py`'s `Read`), and test the case where every input is wrong together: eight cameras at 27 of 40 frames a second agreed with each other, and passed. A change to which cameras `campy-align` puts on the trigger is also run on each rig's longest recordings with `tools/align_compare.py`; a good camera refused or doubted there blocks the merge.

- **At once, before the pull request is ready:** a new program file inside `campy/` that could be silently wrong, or more than 150 changed lines in listed files. One attacker with all four lenses (inputs, environment, lifecycle, contract), then one on the fixes: small size, also where its script says full.
- **At the release, before the version pull request is ready:** every other change to a listed file. One such attacker for each area changed since the last release and not covered by a pass since. Its pull request says in "Checks run": `Attack left for the release: <area>`.
- **No attack:** a new program file outside `campy/` only, and a new file that can't be silently wrong, with the skill's one-line reason.
- **A fix for a red-team fault is not exempt:** its own test doesn't show that it broke nothing else.
- Serious faults are fixed in the same pull request, the rest listed for a follow-up. Four attackers only when the owner asks.
- **Until conductor 0.1.4 is installed,** this section wins where the script asks for a pass on a small change. For the release, list the files with `decide.py --base v<last release> --head origin/dev --list-file .claude/pass-files.txt`.
- Why: the lab-time tools, merged without a pass, had 11 faults; #851 was marked ready without one, and the pass then asked for found 18.

A change to the panel page's tab script (`TABS` in `campy/panelpage.py`) is checked in real browsers with `tools/panel_tabs_check/` before its PR is marked ready, since CI has no browsers: `tabcheck.mjs` on the Mac (Chrome, Edge, Firefox), under the rig lock with the browser lock inside, and `tabcheck_win.py` for Chrome on Windows, on a machine that isn't a rig PC (the Windows 11 VM) unless the owner OKs a rig. The PR gives each browser's result.
