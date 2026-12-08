# .github

Default issue and pull request templates for the repositories of this account that have none of their
own.

## Project inbox

`.github/workflows/project-inbox.yml` runs every hour and keeps the account's project board up to date
with the threads that wait on the account:

- an open pull request that requests the account's review is added with Kind "Review request";
- an open issue or pull request in another account's repository where the account takes part and
  someone else spoke last is added with Kind "Mention or reply";
- an item is archived once the account has answered, once its review is no longer requested, or two
  weeks after its issue or pull request closed, and comes back if the thread needs the account again;
- an item set to Done by hand while its thread is still open counts as dismissed and is left alone.

It reads a classic token with the `project` scope from the `PROJECT_TOKEN` secret and does nothing
while the secret is missing. "Run workflow" on the Actions tab runs it by hand, with a longer look-back
or as a dry run. The logic is in `scripts/project_inbox.py`; `python3 -m unittest discover -s tests`
runs its tests.
