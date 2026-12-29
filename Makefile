# Every check ci.yml runs on a develop -> main pull request, run the same way
# here first. Needs uv, bun and claude on PATH.
.PHONY: release-check check release

release-check: check release

check:
	uv sync --locked
	uv run --locked ruff check citadel tests
	uv run --locked pytest -q
	cd page && bun install --frozen-lockfile && bun test && bun run build
	claude plugin validate --strict plugins/citadel
	claude plugin test plugins/citadel

# Run `git fetch origin main` first: the version must move past main's. A main
# that cannot be read fails; it is never taken as version 0.
release:
	base="$$(git show origin/main:VERSION)" && scripts/release-check.sh "$$base"
