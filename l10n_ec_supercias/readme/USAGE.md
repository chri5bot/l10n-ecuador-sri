Open **Invoicing > Reporting > Supercias Statements** (Spanish: **Estados financieros Supercias**). Only an accounting administrator sees the menu. Create one record per company and year. **Year** (Spanish: **Año**) defaults to the previous calendar year. **Company** (Spanish: **Compañía**) is the current company, and it is shown when more than one company is enabled.

## Compute

**Compute** (Spanish: **Calcular**) reads the posted journal items of that company, in the company currency. Items of child companies are not included. Draft items are not included. Computing again replaces the rows and the warnings.

The ESF takes asset, liability, and equity accounts up to 31 December of the year. Income and expense accounts stay open in Odoo, so the year's income minus expenses is added to `30701` (a loss goes to `30702`) and the result of earlier years to `30601` (a loss goes to `30602`). On the Ecuadorian chart, `3701` maps to `30701`, `3601` to `30601`, and `3602` to `30602`. Amounts already posted on the current-result accounts are replayed year by year, and earlier years are settled first.

The ERI takes income and expense movements from 1 January to 31 December. It leaves out a posted entry of the year that only touches income, expense, and the result rows `30701`, `30702`, `30601`, and `30602`.

On the ESF, a row whose code starts with `1` keeps debit minus credit. Every other ESF row shows credit minus debit. On the ERI, a row whose code starts with `4`, `606`, `700`, or `80` shows credit minus debit. Every other ERI row keeps debit minus credit. Values are rounded to cents. The rows of each statement follow the 2023 plan: **Code**, **Description**, **Value**, the **Unverified** flag, and the **Accounts** behind the row. A total row is bold. A row with no value is muted.

The **Journal items** button (Spanish: **Apuntes contables**) opens the posted items of that row's accounts, up to 31 December. On an ERI row it also starts at 1 January and leaves out the closing entries excluded above. The button is hidden when the row has no accounts.

## Review

The form has pages **ESF rows**, **ERI rows**, and **Warnings** (Spanish: **Filas del ESF**, **Filas del ERI**, **Advertencias**). **Cuadre difference** (Spanish: **Diferencia de cuadre**) is assets minus liabilities minus equity. **Computed on** (Spanish: **Calculado el**) is the last compute. The state is **Draft** or **Computed** (Spanish: **Borrador**, **Calculado**).

The **Check** column is translated. The **Message** column is English.

Each warning names the account or row it is about. The checks are:

- **Account without Supercias code**: the account has a balance and no code. The balance is left out of the files. A zero balance with no code is silent.
- **Code not in the statement**: the code of the account is not a row of the ESF or the ERI. The balance is left out of that statement.
- **Code is a total**: the code points at a total row. Map the account to one of its detail rows. The balance is left out.
- **Unexpected sign**: a row has the opposite sign to the one the plan expects.
- **Assets differ from liabilities plus equity**: the balance sheet does not balance.
- **Comprehensive income booked in equity**: an equity account with a code starting with `305` has movements in the year that rows 800 and 801 do not include. Check them.
- **Year-end closing entry**: an entry closes income and expenses into equity. The ERI does not include it, or includes it when the entry also books other accounts. Check the rows.

Three banners sit on the form.

- **Out of balance** is shown when the statement is computed and **Cuadre difference** is not zero. Review the warnings before filing.
- **To verify** lists the non-zero ERI totals that use a formula inferred from the labels of the plan. No Supercias document states that formula, so check them before filing.
- An information banner is always visible: the TXT files follow the Supercias manual, but they are unverified until the Supercias portal accepts a file. Warnings never block the download.

Changing **Company** or **Year** on a computed statement deletes the rows, the warnings, and the TXT files, and sets the state back to **Draft**.

## Download

**Download ESF** and **Download ERI** (Spanish: **Descargar ESF**, **Descargar ERI**) compute the statement when it is still draft, then download the stored rows. On a computed statement they do not read the books again. Each download replaces the previous file of the same name.

The files are `Supercias-ESF-<year>.txt` and `Supercias-ERI-<year>.txt`. They are UTF-8, with LF line endings. Every row of the plan is one line, `code value`, with two decimals. A negative value has a leading `-`. Zero is `0.00`.

## What is refused

A year that is not four digits, or is below 2000, is refused. A second statement for the same company and year is refused.

The Spanish strings are in `es` and `es_EC`.
