# .github

Default issue and pull request templates for the repositories of this account that have none of their
own.

## Issue forms

New issues start from one of three forms in `.github/ISSUE_TEMPLATE/`:

- **Bug** (label `bug`, type Bug): "What happens" and "What should happen" are required.
- **Task** (label `enhancement`, type Feature): "What" and "Done when" are required.
- **Chore** (label `chore`, type Task): the same fields, for upkeep such as dependencies or settings.

Blank issues are turned off on the web, and each form adds the new issue to the account's project
board (`deldesir/2`) when the person opening it can write to the board.

## Project inbox

`.github/workflows/project-inbox.yml` runs every hour and keeps the account's project board up to date
with the threads that wait on the account:

- an open pull request that requests the account's review is added with Kind "Review request";
- an open issue or pull request in another account's repository where the account takes part and
  someone else spoke last is added with Kind "Mention or reply";
- an item is archived once the account has answered (for a review request, once the review is no
  longer requested and the account has answered), or two weeks after its issue or pull request
  closed, and comes back if the thread needs the account again;
- each run searches the thread activity of the last 72 hours, more than the time between two runs,
  which GitHub starts only a few times a day;
- an item set to Done by hand while its thread is still open counts as dismissed and is left alone.

"Run workflow" on the Actions tab runs it by hand, with a longer look-back
or as a dry run. The logic is in `scripts/project_inbox.py`; `python3 -m unittest discover -s tests`
runs its tests.
