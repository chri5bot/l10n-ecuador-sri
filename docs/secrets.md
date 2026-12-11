# Secrets: keyring, encryption and rotation

The Odoo addons protect the SRI signing certificate with the same module,
`sri_ec.secrets` (core), so hosting operations have **one** format and one runbook.

## What is encrypted

| Data                                                  | Where it lives                                           | Protection                                        |
| ----------------------------------------------------- | -------------------------------------------------------- | ------------------------------------------------- |
| `.p12` password                                       | `l10n_ec.sri.certificate.password_encrypted`             | AES-256-GCM token, key outside the database       |
| `.p12` file (the bytes)                               | `l10n_ec.sri.certificate.p12_encrypted`                  | same scheme; no attachment in the filestore       |
| Master keyring                                        | env `SRI_EC_MASTER_KEY` or file `SRI_EC_MASTER_KEY_FILE` | never in the database, never in `odoo.conf`       |
| Signed / authorized XML, RIDE                         | database / filestore                                     | **not** encrypted (they are public tax documents) |
| Certificate metadata (subject, issuer, RUC, validity) | database                                                 | **not** encrypted                                 |

Both secret fields are write-only in the UI and the ORM: `password` and `p12_file`
always read back empty, and the ciphertext columns are readable by `base.group_system`
only. The plaintext exists only in memory while a document is being signed.

## Token format

```
v<version>$<urlsafe-b64( nonce(12) | ciphertext | tag(16) )>
```

- Cipher: AES-256-GCM, fresh random nonce per encryption.
- Key: `HKDF-SHA256(secret, info = "sri-ec/secrets/v1/key/" + version)`, 32 bytes.
- Associated data: a fixed prefix + the key version + a **context** string. The adapters
  use `l10n_ec.sri.certificate:<database.uuid>:<record id>:<password|p12>`, so a token
  copied to another record, field or database does not decrypt. Wrong key, wrong context
  and a tampered token are the same error on purpose.

## Keyring

`SRI_EC_MASTER_KEY` holds one or more lines `<version>:<secret>`:

```
1:Zq0k...at least 32 characters...
2:Hn7c...at least 32 characters...
```

- The **last line is the current version** (used to encrypt). Older lines only decrypt
  data written before a rotation.
- Version: letters, digits, `-` or `_` (up to 16). Secret: 32+ characters, any text.
  Generate with `openssl rand -base64 48 | tr -d '\n=/+'`.
- `SRI_EC_MASTER_KEY_FILE` points to a file with the same content (Docker/Kubernetes
  secret). It is used only when the variable is empty. **The file must not be readable
  by group or others (`chmod 0600` or `0400`)**; otherwise the key is refused and
  nothing is encrypted or decrypted. With Docker compose secrets set `mode: 0400` and
  make the file owned by the Odoo user.
- Errors never contain key material or plaintext.

## Rotation runbook

1. Generate a new secret and **append** it as the next version (do not remove the old
   line yet):
   ```
   1:<old secret>
   2:<new secret>
   ```
2. Restart Odoo so the new keyring is loaded.
3. As an SRI manager open _Invoicing > Configuration > SRI Ecuador > Certificates_ and
   either press **Rotate certificate password encryption** on the certificate form or
   select the certificates in the list and use _Action > Rotate certificate password
   encryption_. Each certificate is re-encrypted (password and `.p12`) under version 2
   and its _Master key version_ field changes. The action is idempotent and only
   available to SRI managers.
4. Check that every certificate (also archived ones: remove the _Active_ filter) shows
   version 2. The field is derived from both ciphertexts: it reads `mixed (1, 2)` while
   the password and the `.p12` are under different versions (for example after only the
   password was re-entered under the new key). Run the rotation again until no
   certificate shows `mixed` or an old version.
5. Only then remove the old line from the keyring and restart. Keep a backup of the old
   line until the next verified backup/restore drill.

Losing every keyring version that encrypted a certificate means the certificate cannot
be used: upload it again.

## Restoring or duplicating a database

The associated data of each ciphertext includes `database.uuid` (the
`ir.config_parameter` of that name) and the record id. A database that **keeps its
uuid** (a plain restore of a backup, a replica) decrypts normally with the same keyring.
A copy that gets a **new uuid** (Odoo's _Duplicate database_, a neutralized staging
copy, a restore that regenerates the parameter) cannot decrypt its certificates: signing
fails with the "wrong master key, wrong context or tampered data" error even though the
keyring is correct.

Recovery, in order of preference:

1. Keep the original uuid: set `database.uuid` back to the value of the source database
   (_Settings > Technical > Parameters > System Parameters_, or a SQL update) before the
   first use, then restart.
2. Re-enter the certificate: open each affected certificate, upload the `.p12` file and
   type its password again. Both secrets are re-encrypted under the new uuid and the
   current key version.

Do this check in every restore drill (see the rotation runbook).

## Development

Generate a development keyring line `1:<secret>` yourself (see _Keyring_) and export it
as `SRI_EC_MASTER_KEY`; never commit it.
