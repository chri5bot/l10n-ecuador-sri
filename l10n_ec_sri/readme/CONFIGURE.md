## Access rights

- Assign **SRI Electronic Invoicing Manager** (under **Accounting** in user settings; assigned to the root and administrator users by default) to users who manage certificates, rotate certificate encryption, update withholding rates, or mark documents as voided.
- Invoicing users can issue SRI documents, read SRI documents, SRI messages, and withholding lines, and manage reimbursed documents on draft invoices.
- Accounting managers can export the ATS and calculate or edit SRI tax forms.

## Company and tax rounding

- Set the company's 13-digit RUC (ending in `001` for ATS export) and street address on the company record.
- Set the company tax rounding method to **Round per Line** so Odoo totals match SRI per-line totals.

## SRI settings

Go to **Invoicing > Configuration > Settings** and open the **Ecuador SRI** section (visible when the company fiscal country is Ecuador):

- Under **SRI Environment**, set **SRI Environment** to **Testing (pruebas)** (`https://celcer.sri.gob.ec`) or **Production (producción)** (`https://cel.sri.gob.ec`).
- Under **Tax Legends**, fill the fields that apply to the company: **Withholding Agent Resolution**, **Special Taxpayer Number**, **RIMPE Regime** (**Not RIMPE**, **RIMPE - Emprendedor**, or **RIMPE - Negocio Popular**), **Large Taxpayer Resolution**, and **Required to Keep Accounting**.
- Under **Provider RUC**, optionally enter the 13-digit **Provider RUC** sent as `RUC Proveedor` in additional information.
- Keep **Email Authorized Documents** enabled to email the RIDE PDF and authorized XML to the partner using the **SRI: authorized electronic document** email template.
- Leave **SRI Development Mode** (visible to administrators under **SRI Environment**) unticked to connect to the official SRI. When testing against a simulator, tick **SRI Development Mode** while **SRI Environment** is **Testing (pruebas)** and set `SRI_FAKE_URL` in the server environment.

## Signing certificate

Go to **Invoicing > Configuration > SRI Certificates** (or click **Manage certificates** under **Signing Certificate** in Settings):

- Create a certificate record, enter **Name**, upload **Certificate (.p12)**, and enter **Password**.
- Only one certificate is active per company. Creating or unarchiving a certificate archives the previous active one.
- Both **Certificate (.p12)** and **Password** are write-only and stored encrypted.
- After adding a new version line to the master keyring and restarting Odoo, click **Rotate certificate password encryption** on the certificate form (or select certificates in the list and run it from the **Action** menu) to re-encrypt stored secrets with the current key version.
- The daily scheduled action **SRI: certificate expiry alerts** notifies **SRI Electronic Invoicing Manager** users at 60, 30, and 7 days before expiry and once the certificate expires.

## Journals

Go to **Invoicing > Configuration > Journals**:

- Sales journals: tick **Electronic Invoicing (SRI)** and set the 3-digit emission entity, 3-digit emission point, and emission address. Journals without **Electronic Invoicing (SRI)** never create SRI documents.
- Purchase journals for purchase settlements (type `03`): tick **Electronic Invoicing (SRI)** and set a dedicated 3-digit emission entity, 3-digit emission point, and emission address. Regular vendor bills posted in the same journal are not sent to the SRI.
- Withholding journals: create a dedicated miscellaneous journal (for example, `Retenciones`), tick **Electronic Invoicing (SRI)**, and set its 3-digit emission entity and 3-digit emission point. The journal cannot contain posted non-withholding entries and cannot be the company's exchange difference, cash basis, opening balance, or default miscellaneous journal.

## Taxes and partners

Go to **Invoicing > Configuration > Taxes**:

- IVA percentage codes come from the tax group type. Set **SRI Percentage Code** to override it (`6` no objeto, `7` exento, `8` diferenciado).
- Set **SRI ICE Code** (up to 4 characters) on ICE taxes.
- Income tax withholding codes use the tax ATS code; VAT withholding codes come from the tax percentage.
- In **Invoicing > Configuration > Settings** (**Ecuador SRI** section, **Withholding Rates**), click **Update withholding rates from SRI table** to align unused income withholding taxes and their names with the verified SRI rate table. Taxes already used on posted entries are not changed and are listed in a warning notification so an accountant can archive and duplicate each one with the SRI rate.
- On Ecuadorian partner records, tick **Related Party (SRI)** when applicable for withholdings.
