# Contributing

- **Branches:** `feature/<topic>` or `bug/<topic>`, from `main`.
- **Commits:** [Conventional Commits](https://www.conventionalcommits.org): `feat:`, `fix:`, `docs:`,
  `refactor:`, `test:`, `chore:`. Mark breaking changes with `!`.
- **No tool or AI attribution** in commits, branches or pull requests: no co-author trailers,
  session links or "generated with" lines.
- **Versions:** [Semantic Versioning](https://semver.org), one version for the whole repository,
  recorded in `CHANGELOG.md` and `card/package.json`. Tag releases `vX.Y.Z`. Before 1.0, a minor
  version may break things. `schemaVersion` in the file formats is separate, and changes only when
  existing files would stop working.
