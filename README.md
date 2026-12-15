# Ecuador localization for Odoo: SRI electronic invoicing, Supercias, bank files and payroll

[![Pre-commit Status](https://github.com/chri5bot/l10n-ecuador-sri/actions/workflows/pre-commit.yml/badge.svg?branch=19.0)](https://github.com/chri5bot/l10n-ecuador-sri/actions/workflows/pre-commit.yml?query=branch%3A19.0)
[![Build Status](https://github.com/chri5bot/l10n-ecuador-sri/actions/workflows/test.yml/badge.svg?branch=19.0)](https://github.com/chri5bot/l10n-ecuador-sri/actions/workflows/test.yml?query=branch%3A19.0)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/chri5bot/l10n-ecuador-sri/tree/19.0)

Odoo Community modules for Ecuador: electronic invoices, credit and debit notes,
withholdings, purchase settlements and dispatch guides for the SRI; supplier vouchers,
point of sale, bank payment files, Supercias financial statements and payroll. The SRI
logic lives in a pure Python package, `sri_ec`, in `core/`; the addons map Odoo records
to it.

This is the **19.0** branch, the maintained one. The `16.0` branch holds the two Odoo 16
addons without active maintenance; contributions are welcome there too.

Licence: AGPL-3. Status: beta. The tests use a simulated SRI only (see [Tests](#tests)).

<!-- prettier-ignore-start -->
[//]: # (addons)

Available addons
----------------
addon | version | maintainers | summary
--- | --- | --- | ---
[l10n_ec_bank](l10n_ec_bank/) | 19.0.1.0.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Export supplier payments as the CM SHORT bank file (Pichincha, Internacional, BGR)
[l10n_ec_payroll](l10n_ec_payroll/) | 19.0.1.16.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Ecuadorian payroll on OCA payroll (IESS, décimos, fondos de reserva)
[l10n_ec_sri](l10n_ec_sri/) | 19.0.1.7.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Electronic invoices, credit and debit notes and withholdings for the SRI (Ecuador)
[l10n_ec_sri_pos](l10n_ec_sri_pos/) | 19.0.1.0.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Every point of sale order becomes an electronic invoice signed and sent to the SRI
[l10n_ec_sri_purchase](l10n_ec_sri_purchase/) | 19.0.1.0.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Import the electronic vouchers received from suppliers as draft vendor bills
[l10n_ec_sri_stock](l10n_ec_sri_stock/) | 19.0.1.1.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Electronic dispatch guide (guía de remisión) for the SRI (Ecuador) from delivery orders
[l10n_ec_supercias](l10n_ec_supercias/) | 19.0.1.0.0 | <a href='https://github.com/chri5bot'><img src='https://github.com/chri5bot.png' width='32' height='32' style='border-radius:50%;' alt='chri5bot'/></a> | Annual ESF and ERI TXT files for the Superintendencia de Compañías portal

[//]: # (end addons)
<!-- prettier-ignore-end -->

## Try it

[Open the branch in GitHub Codespaces](https://codespaces.new/chri5bot/l10n-ecuador-sri/tree/19.0),
or in any editor that supports dev containers. The first start takes several minutes: it
creates a `demo` database with every addon of this branch, an invented company, a
throwaway signing certificate and the SRI simulator. Then open port 8069 and log in as
`admin` / `admin`. Invoices you post there go to the simulator, never to the SRI. The
Odoo log is in `/tmp/odoo.log`; `bash .devcontainer/start.sh` restarts Odoo.

Keep port 8069 private: the password is public. A codespace uses the quota of your own
GitHub account.

## Install

Requirements: Odoo 19.0 Community, the `l10n_ec` chart of accounts, Python 3.10 or
later.

1. Clone this branch and install the Python dependencies in the environment Odoo runs in
   (Odoo's own requirements installed first), from the repository root:

   ```sh
   pip install -r requirements.txt
   ```

   This installs `sri_ec` from `core/` and `xlsxwriter`. Every addon declares `sri_ec`
   in `external_dependencies`, so Odoo refuses to install it when the package is
   missing. `sri_ec` needs `cryptography>=42`; an older system `pyOpenSSL` may need
   upgrading with it (see the note in `docker/Dockerfile`).

2. Add the repository root to `addons_path` and update the apps list.
3. Install `l10n_ec_sri`, then the others you need. `l10n_ec_bank` and
   `l10n_ec_supercias` depend only on `account` and `l10n_ec`. `l10n_ec_payroll` also
   needs [OCA payroll](https://github.com/OCA/payroll) in `addons_path` (see its README
   for the tested version).

## Use with the real SRI

The addons send to the official SRI web services unless a simulator is set. To issue
real documents you need, besides installing:

- A `.p12` signing certificate of the issuer, uploaded in the company's SRI settings.
- The master key that encrypts the certificate, set on the Odoo server as
  `SRI_EC_MASTER_KEY` or `SRI_EC_MASTER_KEY_FILE` ([docs/secrets.md](docs/secrets.md)).
- The company data (RUC, legal name, address, accounting and taxpayer fields) and the
  SRI environment, `pruebas` or `produccion`, in the Ecuador SRI block of the accounting
  settings.
- On each sales journal, _Electronic Invoicing (SRI)_ with its establishment and
  emission point.

`l10n_ec_sri` documents each step. Start in `pruebas`.

## Tests

No test contacts the real SRI or a bank. The core tests use fixtures and a fake SRI
server (`python -m sri_ec.fake_sri`); the Odoo tests run against that simulator too.

```sh
scripts/test-core.sh                  # core: pytest and ruff, needs uv
scripts/odoo-test.sh l10n_ec_sri      # one addon in Docker, on a fresh database
```

`scripts/odoo-test.sh` builds `docker/Dockerfile`, installs `l10n_ec` and the module and
runs its tests. `COVERAGE=1 COVERAGE_MIN=80` adds a coverage gate.

GitHub Actions runs the core tests and the addon tests on each push and pull request,
against Odoo and OCB, with the [OCA images](https://github.com/OCA/oca-ci) and a
workflow adapted from the
[OCA template](https://github.com/OCA/oca-addons-repo-template).

Eight core tests compare the shipped SRI and Supercias tables with the official texts.
The texts are not in this repository, so those tests are reported as skipped until you
add them; the paths and sources are in
[docs/research/SOURCES.md](docs/research/SOURCES.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report bugs at
<https://github.com/chri5bot/l10n-ecuador-sri/issues>.

## Credits

Copyright (C) 2026 Christian Patricio Torres Ávila. Source:
<https://github.com/chri5bot/l10n-ecuador-sri>.

[docs/CREDITS.md](docs/CREDITS.md) lists the code and data taken from other projects.
The Odoo Community `l10n_ec` data copies used by the tests (LGPL-3) are credited in
`core/tests/fixtures/*/README.md`.

## Support

If this project is useful to you, you can sponsor it at
<https://github.com/sponsors/chri5bot>.
