This module depends on the Odoo modules `l10n_ec`, `account`, and `mail`, and on the Python packages `cryptography`, `lxml`, `requests`, `sri_ec`, and `xlsxwriter`.

Install the Python dependencies, including the `sri_ec` package in `core/`, from the repository root before installing the module:

```bash
pip install -r requirements.txt
```

`sri_ec` requires Python 3.9 or later and installs `cryptography>=42`, `lxml`, and `requests`.

Before uploading a `.p12` signing certificate, configure the master encryption keyring on the Odoo server using one of these environment variables:

- `SRI_EC_MASTER_KEY`: keyring content directly in the environment.
- `SRI_EC_MASTER_KEY_FILE`: path to a UTF-8 file readable only by its owner (mode `0600` or `0400`), used when `SRI_EC_MASTER_KEY` is empty.

Each non-empty line (ignoring lines starting with `#`) has the format `<version>:<secret>`:

- `<version>`: 1 to 16 ASCII letters, digits, `-`, or `_`.
- `<secret>`: at least 32 characters.
- The last line is the current version used for new encryptions. Keep older lines in the keyring until all certificates have been rotated.

When upgrading from `16.0.1.0.x`, provide both the legacy Fernet key (`SRI_EC_MASTER_KEY` with `SRI_EC_MASTER_KEY_VERSION` and `SRI_EC_MASTER_KEY_V<n>`, or `SRI_EC_LEGACY_MASTER_KEY`) and the new keyring (`SRI_EC_MASTER_KEY_FILE` or `SRI_EC_MASTER_KEY`) during the upgrade, then remove the legacy Fernet key from `SRI_EC_MASTER_KEY` and restart Odoo.

To change the HTTP connect and read timeouts for SRI SOAP calls (default `5,30` seconds), set the `l10n_ec_sri.timeout` system parameter.
