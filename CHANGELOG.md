# Changelog

## 0.1.3
* Shorter `action.yml` description so the action can be listed on the GitHub Marketplace. No code changes.

## 0.1.2
* New `smellwatch comment` command: a markdown summary of a change, written for pull-request comments.
* New GitHub Action (`action.yml`): installs SmellWatch, analyses the pull request, writes a job summary and posts
  or updates one sticky comment. Informational only: it never fails the pull request.
* SmellWatch now runs on its own pull requests.

## 0.1.1
* Documentation and package metadata only: rewritten README, project links, author, changelog, contributing guide.

## 0.1.0
* First release: `collect`, `diff`, `trend`, `predict`, `friction`, `report`, `track`, `hook`.
* Linter adapters for ruff, pylint and ESLint, plus a zero-dependency built-in fallback.
* Linter crashes stop the run instead of being recorded as "zero smells".
* Windows hardening: no `/dev/null`, explicit UTF-8, BOM-tolerant config loading.
