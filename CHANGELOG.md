# Changelog

Every release of citadel. Versions follow [semantic versioning](https://semver.org); each release is the `main` commit tagged `v<version>`, with a GitHub release carrying the section below.

## [Unreleased]

### Changed

- The voice vocabulary no longer lists `gitter` among the known agent roles.

## [0.1.1] — 2026-12-29

### Added

- Automatic checks on GitHub: a pull request into `main` runs the whole check on Linux and macOS, and merging it publishes the release.

### Fixed

- On a Mac with a slow name lookup, the page now says at once that Citadel is stopped or why it cannot start, where it could stay unreachable for half a minute or more.

## [0.1.0] — 2026-12-29

First release.
