## Invoices, credit notes, debit notes and purchase settlements

- Posting a customer invoice (`01`), credit note (`04`), or debit note (`05`) in an SRI-enabled sales journal builds the XML, validates it against the XSD, signs it, and triggers the scheduled action **SRI: send and query electronic documents** (runs every 5 minutes).
- Posting a vendor bill of document type **Settlement of purchase of goods or provision of services** (`03`) in an SRI-enabled purchase journal issues it to the SRI under the journal series (`LiqCo 001-004-000000001`). Only IVA taxes are allowed, and the supplier must have an identification (final consumer is refused).
- Header buttons on the move form:
  - **Send to SRI**: sends a signed document immediately.
  - **Check authorization**: queries the SRI when the status is **Received by the SRI**, **In process**, or **Communication error**.
  - **Retry (same key)**: re-signs and resends a posted document in **Rejected (DEVUELTA)** or **Not authorized** status while keeping the original access key.
  - **Download XML**: downloads the authorized XML (or the signed XML before authorization).
  - **Regenerate RIDE**: renders the RIDE PDF again for an authorized document and resets automatic retries. If PDF rendering fails after authorization, the document stays authorized and the scheduled action retries up to 5 times. The partner email is sent once the PDF exists.
  - **Mark as voided in SRI**: opens the voiding wizard for SRI managers on authorized documents.
- Use the **SRI rejected**, **SRI voided**, and **SRI in process** search filters on invoices, or open **Invoicing > Customers > SRI Documents** to review all documents and SRI messages.

## Reimbursed expenses

- On a draft customer invoice or purchase settlement, open the **Reimbursements** tab and add each supplier document paid on behalf of the customer.
- Fill **Supplier ID Type**, **Supplier ID**, **Supplier Type**, **Payment Country** (default `593`), **Document Type**, **Number** (establishment, emission point, sequential), **Issue Date**, **Authorization No.**, and at least one tax line (**Tax**, **Base**, **Tax Amount**).
- **Tax Amount** is computed from **Base** and **Tax** and can be edited manually to match the supplier document.
- When at least one row is present, the XML carries `codDocReembolso` `41` and the reimbursement totals, and the RIDE prints the reimbursed documents.

## Withholdings

- Open a posted vendor bill and click **Withholding** to open the **Withholding (retención)** wizard.
- Select **Withholding Journal**, **Withholding Date**, **Support Type** (default `01`), and optional **Supporting Authorization No.** (10, 37, or 49 digits; prefilled from the bill's **ATS** tab or from an authorized purchase settlement).
- For each bill line, choose **Income Tax Withholding** and/or **VAT Withholding**. Rows with the same tax, account, and report tags are summed and rounded half up.
- Click **Issue Withholding** to create and post a miscellaneous entry numbered `Ret 001-002-000000001`. The entry debits the bill's payable account, credits each withholding liability account with its report tags, reconciles the payable with the bill, and creates the SRI document.
- View issued withholdings under **Invoicing > Vendors > Withholdings (SRI)** or via the **Withholdings** smart button on the bill.
- A bill can have one active withholding. Resetting a rejected withholding to draft undoes the reconciliation; reposting restores it and keeps the number and access key.

## Voiding authorized documents

- Void the document in the SRI portal first, then click **Mark as voided in SRI** on the invoice, entry, or SRI document.
- Enter **Voided On** (not in the future, not before the authorization date) and an optional **Reference or Reason**, then click **Mark as voided**. Nothing is sent to the SRI.
- The SRI document enters the terminal state **Voided in the SRI**, keeps its access key and sequential, posts a note on the source record, and unlocks **Reset to Draft** and **Cancel** on the move. Reset the voided move to draft first and then cancel it; posting it again is refused.

## Exporting the ATS

- Open **Invoicing > Reporting > Export ATS**.
- Choose **Company**, **Year**, **Month** (default: previous month), and **Default Payment Form**, then click **Generate** and **Download** to get `ATmmaaaa.zip`.
- On vendor bills, enter **Supplier Authorization No.** and **Support Type (SRI)** in the **ATS** tab.
- Sales (`18`, `04`, `05`, or `41` for reimbursements) are aggregated per customer, document type, and emission (`E` electronic, `F` physical), with credit notes subtracting.
- Purchases include posted vendor bills and purchase settlements; authorized withholdings fill the retention fields.
- Annulled records include cancelled numbered documents never authorized by the SRI; documents voided in the SRI portal are excluded from sales, purchases, and annulled records.
- Unauthorized electronic documents are omitted and listed under **Review**. Mapping errors block generation and list up to 25 documents.

## SRI tax forms 104 and 103

- Open **Invoicing > Reporting > Calculate an SRI Tax Form** (or create a return under **Invoicing > Reporting > SRI Tax Forms (104 / 103)** and click **Calculate** on its form).
- Choose **Form** (**Form 104 - VAT** or **Form 103 - Income tax withholdings**), **Company**, **Year**, and **Month** (default: previous month), then click **Calculate**.
- One return is stored per company, form, and month. Clicking **Calculate** again recalculates from posted documents while keeping typed-in manual casilleros.
- Use **Show all casilleros** and **Show only the casilleros with a value** to switch the **Casilleros** tab view.
- Edit manual casilleros in the **Manual** column; untick **Typed in** to restore the default value. Click the magnifying glass icon on a casillero or retention code row to open the contributing journal items.
- Casilleros marked **To verify** use formulas inferred from the form layout; verify them against the SRI portal before filing.
- Form 103 adds the **By retention code** tab. Both forms include the **ATS cross-check** tab (updated on **Calculate** or **Check against the ATS**, tolerance 0.01).
- Click **Print PDF** for a Spanish working draft or **Export XLSX** for a workbook with the form, **By code** (on 103), and **ATS cross-check** sheets.

## What the module refuses

The module stops these actions with an error message (in Spanish when `es` or `es_EC` is active):

- Resetting or cancelling an authorized document before marking it voided.
- Resetting or cancelling a document already sent to the SRI and waiting for a response.
- Posting or issuing a voided document again.
- Issuing an SRI document in a currency other than USD.
- Invoicing a final consumer (*consumidor final*) above USD 50.
- Posting without an active or unexpired signing certificate.
- Posting a purchase settlement with non-IVA taxes.
- Withholding a foreign-currency vendor bill.
- Withholding a bill that is already paid or has less open payable than withheld.
- Withholding a bill that already applies withholding taxes in its lines.
- Withholding a bill that already has an active withholding, is an unauthorized purchase settlement, or is being withheld by another user.
- Resetting or cancelling a vendor bill with an active withholding.
- Posting non-withholding entries in a withholding journal, or enabling SRI on an automatic or mixed miscellaneous journal.
- Selecting an income withholding tax whose rate differs from the SRI table (checked before a sequential is used).
