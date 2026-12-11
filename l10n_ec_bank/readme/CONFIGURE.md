On the bank form, set **Financial institution code** and **Payment file format**. **Payment file format** belongs on the bank that issues the payments.

On the bank account form, after **Bank**, set **Account type** to **Savings** or **Checking** (Spanish: **Ahorros**, **Corriente**).

On the bank journal, set the journal bank account to an account of the issuing bank.

On each partner you pay, the identification type must be the Ecuadorian cédula, RUC, or passport. The file writes those as `C`, `R`, and `P`. Any other type is an error.

The module fills **Financial institution code** once, on install, for these banks of `l10n_ec`. A later update of the module does not overwrite a code you edit.

- Pichincha: `10`, format **Banco Pichincha**
- Guayaquil: `17`, no format
- Pacífico: `30`, no format
- Internacional: `32`, format **Banco Internacional**
- Produbanco: `36`, no format
- Bolivariano: `37`, no format
- Banco General Rumiñahui: `42`, format **Banco General Rumiñahui**

Set the code by hand for any other bank. Cooperative codes differ from one bank list to another. A journal whose bank has no **Payment file format** cannot export.
