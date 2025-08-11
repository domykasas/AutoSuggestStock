# Changelog

All notable changes to this project will be documented in this file.

The format is based on Keep a Changelog, and this project adheres to Semantic Versioning.

## [Unreleased]

- Planned: editable filter thresholds, export settings persistence, and Intel/ARM universal macOS packaging.

## [0.1.1] - 2025-08-11

### Fixed
- Release workflow: set contents: write permission and pass GITHUB_TOKEN to softprops/action-gh-release to fix 403 on release creation
- macOS x86_64 builds: add macos-13 runner and proper asset naming

## [0.1.0] - 2025-08-11

### Added
- Tkinter/ttk GUI with progress, table, and logs
- CLI fallback when GUI unavailable
- CoinMarketCap PRO/Public source selection with explicit logging
- API key toggle, masked input, and persisted settings (`config.json` ignored by git)
- "Show all" toggle to display the full ranked list
- Filtering toggle with in-app explanation and CLI/GUIs logs of thresholds
- Copy selected/all rows to clipboard (TSV with headers)
- Save selected/all rows to CSV/TSV/JSON via dialog
- Clickable coin links opening CoinMarketCap pages
- README with simple Score explanation and setup instructions
- GitHub Actions workflow to build Windows, Linux, macOS (arm64 and x86_64) executables and upload to Releases on tag

### Changed
- Replaced PySimpleGUI with Tkinter/ttk; removed PySimpleGUI dependency
- Currency formatting respects selected `CONVERT` symbol

### Fixed
- Reliable table refresh on update
- Console output mirrored in GUI runs for visibility

[Unreleased]: https://github.com/domykasas/AutoSuggestStock/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/domykasas/AutoSuggestStock/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/domykasas/AutoSuggestStock/releases/tag/v0.1.0
