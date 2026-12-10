# sri-ec

Pure-Python core (no Odoo imports) for SRI Ecuador electronic invoicing. See the
repository root README for the overall layout.

Modules shared by the Odoo adapters: `secrets` (AES-256-GCM tokens, versioned keyring,
see `docs/secrets.md`), `ride` (signed XML to RIDE data, render retry policy) and
`taxmap` (tax group / override fields to SRI codes).
