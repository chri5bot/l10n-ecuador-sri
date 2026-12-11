# Contributing

Bugs and proposals go to the
[issue tracker](https://github.com/chri5bot/l10n-ecuador-sri/issues). For a bug, give
the Odoo version, the module version, the steps and what you expected. Never attach a
certificate, a master key or a real taxpayer's documents.

## Pull requests

- Open them against the branch of the Odoo version you fix: `19.0` is maintained, `16.0`
  is not (a fix there is welcome, but nobody reviews on a schedule).
- Write the failing test first, then the change. Tests ship with the behavior.
- Keep the core free of Odoo imports. Addons only map records to core dataclasses, store
  state and render the UI.
- A resent SRI document keeps its access key and sequential; never renumber one.
- Tests use fixtures and the fake SRI only. Test data is synthetic: invented RUCs and
  cédulas with valid check digits, no real people or companies.
- Use [Conventional Commits](https://www.conventionalcommits.org/) in English. Put
  formatting-only changes in their own commit.
- Contributions are licensed under AGPL-3, like the rest of the repository.

## Checks

```sh
pip install pre-commit
pre-commit install
pre-commit run --all-files            # formatting, linters, README and manifest checks
scripts/test-core.sh                  # core tests
scripts/odoo-test.sh <module>         # addon tests in Docker
```

README files are generated: edit the fragments in `<addon>/readme/` and run pre-commit,
never `README.rst` or `static/description/index.html`.

Text style: short, factual sentences. Say what the module does, how to set it up and
what it does not do. No marketing.
