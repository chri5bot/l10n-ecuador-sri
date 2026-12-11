Open **Import Supplier Vouchers** (Spanish: **Importar comprobantes de proveedores**) or **Received Vouchers (SRI)** (Spanish: **Comprobantes recibidos (SRI)**). Both menus share the payables menu.

The wizard accepts three inputs together:

- **XML or ZIP files**. XML from the supplier, or a ZIP of those files.
- **SRI Report (.txt)**. The "comprobantes recibidos" file from the SRI portal.
- **Access Keys**. One key per line, or keys separated by spaces.

**Import** builds the summary. **Close** leaves the wizard. The inbox is **Received Vouchers (SRI)**. Rows are not created by hand. The list opens grouped by state.

## What each voucher becomes

An invoice (01) and a debit note (05) become a draft vendor bill. A credit note (04) becomes a draft vendor credit note. The bill keeps the document type, the number, the date, the authorization number (or the access key when the XML has no authorization number), and the company support code.

The partner is the supplier with that RUC. A missing partner is created with the RUC identification type, the address from the voucher, and country Ecuador.

A product is set when a vendor pricelist line of that supplier has the same product code as the line's main code on the voucher. Otherwise the line has no product and uses **Default Expense Account**.

A credit note is linked to the original vendor bill (`reversed_entry_id`) when a vendor bill of the same supplier and company has that document number in its name. A debit note uses `debit_origin_id` with the same search. When no bill matches, the draft is still created, with no link.

A debit note with more than one tax total becomes one line per tax base. The original reason texts are joined into the line label.

The bill stays in draft. When its total differs from the voucher by more than 0.01, or the voucher's own amounts do not match, the bill and the inbox row are flagged.

The bill banner reads: "Supplier voucher: the total of this bill differs from the total of the voucher it was imported from. Check the lines before posting." Spanish: "Comprobante de proveedor: el total de esta factura difiere del total del comprobante del que se importó. Revise las líneas antes de confirmar."

The inbox row reads: "The bill total differs from the voucher total: check the bill lines." Spanish: "El total de la factura difiere del total del comprobante: revise las líneas de la factura."

The bill chatter reads: "Imported from voucher %(key)s. The bill total %(bill)s differs from the voucher total %(voucher)s: check the lines." Spanish: "Importada del comprobante %(key)s. El total de la factura %(bill)s difiere del total del comprobante %(voucher)s: revise las líneas."

## Inbox

States are **Pending**, **Imported**, **Duplicate**, **Rejected**, and **Error**.

**Retry** is shown for **Pending**, **Rejected**, and **Error**. **Open Bill** opens the linked vendor bill. Filters include **Pending**, **Imported**, **Rejected or Error**, and **Total Differs**.

Invoicing users can read, create, and update rows. An **SRI Manager** can also delete them. Each company sees its own rows.

The scheduled action **SRI: fetch received supplier vouchers** runs every 10 minutes and processes 50 pending rows. It runs again while pending rows remain.

## Summary and limits

The wizard summary counts **Imported**, **Duplicates**, **Rejected**, **Skipped**, **Errors**, **Waiting for the SRI**, and **Queued**.

A ZIP may contain at most 500 XML files, each at most 5 MB, and 50 MB of XML in total. Over that limit: "%s is too large: at most %s XML files of 5 MB are accepted." Spanish: "%s es demasiado grande: se aceptan como máximo %s archivos XML de 5 MB." The same message is used when the 50 MB total is exceeded.

Up to 50 SRI queries run inside the wizard. Above that, the rows stay **Pending** and the summary says "The queued vouchers are fetched in the background in a few minutes." Spanish: "Los comprobantes en cola se obtienen en segundo plano en unos minutos."

## What a row can say

The Spanish text of every message is in the `es` and `es_EC` translations.

- **Rejected**: the voucher was not issued to the company, the SRI has no authorization for
  the key, or the SRI answers that it is not authorized or was voided. The identifier and
  text the SRI returned are stored in **SRI Messages**.
- **Pending**: the SRI did not answer. The scheduled action retries; after 10 attempts the
  row becomes **Error**.
- **Duplicate**: a vendor bill of the company already stores that access key. The row links
  that bill.
- **Error**: the company has no RUC, there is no purchase journal, or no purchase tax matches
  a tax of the voucher. The message names the tax; create it (or set its SRI percentage
  code) and import again.
- **Not checked at the SRI**: shown on an imported row when the online check is off.

The import summary also lists inputs that cannot be read, each with its reason: a file that
is not XML or ZIP, a corrupt or encrypted ZIP entry, an invalid access key. Nothing to
import is refused.
