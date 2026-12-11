## Access rights

- Assign **SRI Manager** (under **Ecuador SRI** in user settings; implied by system administrators) to users who configure SRI settings, manage certificates, rotate certificate encryption, update withholding rates, or mark documents as voided.
- Invoicing users can issue SRI documents, read SRI documents and messages, and manage reimbursed documents on draft invoices.
- Accounting managers can export the ATS and calculate or edit SRI tax forms.

## Company and tax rounding

- Set the company's 13-digit RUC (ending in `001` for ATS export) and street address on the company record.
- Set the company tax rounding method to **Round per Line** so Odoo totals match SRI per-line totals.

## SRI settings

Go to **Invoicing > Configuration > Settings** and open the **Ecuador SRI** section (visible when the company country is Ecuador):

- Set **SRI Environment** to **Testing (celcer)** (`https://celcer.sri.gob.ec`) or **Production** (`https://cel.sri.gob.ec`).
- Fill the fields under **Issuer legends**: **Trade Name**, **Provider RUC** (13 digits), **Required to Keep Accounting**, **Special Taxpayer Number** (3 to 13 characters), **Withholding Agent Resolution** (digits only, up to 8 characters), **Large Taxpayer Resolution**, and **RIMPE Regime** (**Not RIMPE**, **Emprendedor**, or **Negocio Popular**).
- Under **Email authorized documents**, keep **Email Authorized Documents** enabled to email the authorized XML and RIDE PDF to the partner, and select **Authorized Document Email** (default: **SRI: authorized electronic document**).
- Under **Development endpoints**, leave **SRI Endpoint Override** empty and **Use SRI Simulator (development)** unticked to connect to the official SRI. When testing against a simulator, set **SRI Endpoint Override** or tick **Use SRI Simulator (development)** with `SRI_FAKE_URL` set in the server environment while **SRI Environment** is **Testing (celcer)**.

## Signing certificate

Go to **Invoicing > Configuration > SRI Ecuador > Certificates** (or click **Manage certificates** in Settings):

- Create a certificate record, set **Name**, upload **File (.p12)**, enter **Certificate Password**, and keep **Active Certificate** ticked.
- Only one certificate can be active per company. Activating a certificate deactivates the previous one.
- Both **File (.p12)** and **Certificate Password** are write-only and stored encrypted.
- After adding a new version line to the master keyring, click **Rotate certificate password encryption** on the certificate form (or from the list action menu) to re-encrypt stored secrets with the current key version.
- The daily scheduled action **SRI: certificate expiry reminders** notifies SRI managers at 60, 30, and 7 days before expiry and once the certificate expires.

## Journals

Go to **Invoicing > Configuration > Journals**:

- Sales journals: tick **Electronic Invoicing (SRI)** and set the 3-digit emission entity, 3-digit emission point, and emission address. Journals without **Electronic Invoicing (SRI)** never create SRI documents.
- Purchase journals for purchase settlements (type `03`): tick **Electronic Invoicing (SRI)** and set a dedicated 3-digit emission entity, 3-digit emission point, and emission address. Regular vendor bills posted in the same journal are not sent to the SRI.
- Withholding journals: create a dedicated miscellaneous journal (for example, `Retenciones`), tick **Electronic Invoicing (SRI)**, and set its 3-digit emission entity and 3-digit emission point. The journal cannot contain posted non-withholding entries and cannot be the company's exchange difference, cash basis, opening balance, or default miscellaneous journal.

## Taxes and partners

Go to **Invoicing > Configuration > Taxes**:

- IVA percentage codes come from the tax group type. Set **SRI Percentage Code** to override it (`6` no objeto, `7` exento, `8` diferenciado).
- Set **SRI ICE Code** (4 characters) on ICE taxes.
- Income tax withholding codes use the tax ATS code; VAT withholding codes come from the tax percentage.
- In **Invoicing > Configuration > Settings** (**Ecuador SRI** section), click **Update withholding rates from SRI table** to align unused income withholding taxes and their names with the verified SRI rate table. Taxes already used on posted entries are not changed and are listed in a warning notification so an accountant can archive and duplicate each one with the SRI rate.
- On supplier records, tick **Related Party (SRI)** when applicable for withholdings.
