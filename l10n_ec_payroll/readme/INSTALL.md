Install the Python package `sri_ec` from the repository root, in the environment Odoo runs in:

```
pip install ./core
```

The module depends on the Odoo modules `payroll` (OCA), `l10n_ec` and `account`.

| Dependency | Tested version |
| --- | --- |
| Odoo | Community 19.0 only (there is no Odoo 16 payroll addon) |
| OCA `payroll` (LGPL-3) | 19.0 at commit [`58f8a39`](https://github.com/OCA/payroll/commit/58f8a39799383ef98d50097f81f4abcc6dd03782) (19.0 tip on 2026-10-05), pinned in `docker/Dockerfile` |
| `sri_ec` | Python 3.9 or later, from `core/` |

Add the OCA payroll repository to `addons_path` next to this one.

Do not install this module next to Odoo Enterprise Payroll (`hr_payroll`): both declare the same models (`hr.payslip`, `hr.salary.rule`, ...). The manifest sets `"excludes": ["hr_payroll"]`, so Odoo refuses the installation. On an existing database, update the apps list first.
