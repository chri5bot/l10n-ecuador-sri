On vendor payments (**Invoicing > Vendors > Payments**), select payments in the list or open one form. Choose **Action > Export bank payment file** (Spanish: **Exportar archivo de pagos bancarios**). Only an accounting administrator sees the action.

The wizard title is **Export bank payment file**. It shows the selected payments and three banners:

- **Unverified:** (Spanish: **Sin verificar:**) "no bank has accepted a file written by this module yet. Upload a first file with one small payment and check the result before relying on it." Spanish: "ningún banco ha aceptado todavía un archivo escrito por este módulo. Suba un primer archivo con un pago pequeño y revise el resultado antes de confiar en él."
- **Fix before exporting:** (Spanish: **Corrija antes de exportar:**) one line per error, `payment name: reason`. **Export** stays hidden while this banner is present.
- **Already exported:** (Spanish: **Ya exportado:**) "Exported before: %s. Exporting again is allowed." Spanish: "Exportados antes: %s. Se puede exportar de nuevo." Exporting again is allowed.

**Export** (Spanish: **Exportar**) writes the file and leaves the wizard open. **Download** (Spanish: **Descargar**) appears after that. **Close** (Spanish: **Cerrar**) leaves the wizard.

The file name is `PAGOS_<FORMAT>_<YYYYMMDD>_<NN>.txt`. `FORMAT` is `PICHINCHA`, `INTERNACIONAL`, or `BGR`. The date is today's date for the user. `NN` starts at `01` and increases by one for each file that company and format write that day. Journals that use the same format share that counter.

The file is tab-separated text. The reference is the payment memo, or the payment name when the memo is empty. When the issuing format is Banco Pichincha and the beneficiary account is at that same bank, the beneficiary bank code is blank. Payments are numbered in creation order.

The attachment is stored on the selected payment with the lowest id. Every selected payment gets **Bank file exported on** and **Bank payment file** (Spanish: **Archivo bancario exportado el**, **Archivo de pagos bancarios**) pointing at that same file. Both fields show on the payment form once they have a value.

Payments of companies you cannot see are left out of the wizard. If none of the selected payments remain, the wizard does not open.

The wizard refuses the selection before it opens when nothing is selected, when a payment is not outbound, when the payments belong to different companies or journals, when a payment is in draft or cancelled, or when the bank of the journal has no supported file format (a journal without a bank account falls in this case).

Each remaining problem is listed in the wizard, one line per payment, with the payment name first. The module checks that:

- the payment has a recipient bank account, and that account has a type and a financial institution code;
- the partner has a supported identification type;
- the payment is in USD.

The file check adds its own lines when the value still fails. Account numbers, cédulas, and RUCs must be digits after `-`, `.`, `/`, and tabs are removed. A passport may use letters and digits. Names and references are turned into upper-case ASCII, and an empty name is an error. The amount must be positive and have at most two decimals.

A value that still fails these rules is reported with the field name and the limit it broke (digits only, maximum length, amount with at most two decimals, supported identification or account type, beneficiary name present).

The Spanish strings are in `es_EC`. There is no `es` translation.
