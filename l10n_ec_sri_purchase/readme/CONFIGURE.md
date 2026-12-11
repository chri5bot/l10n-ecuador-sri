Set the company country to Ecuador. The **Ecuador SRI** section of the accounting settings is then visible to an **SRI Manager**.

- Set **SRI Environment** to **Production** to query the real SRI, or **Testing (celcer)** for the test environment. Leave **SRI Endpoint Override** empty and **Use SRI Simulator (development)** off. The authorization query does not use the signing certificate.
- Set the company tax ID. The buyer on the voucher must equal that tax ID, or the first 10 characters of it.
- Keep a purchase journal.
- Keep a purchase tax for each SRI tax code and percentage code that appears on the vouchers. A missing tax stops that voucher and creates no bill.

In the same settings screen, section **Supplier vouchers**:

- **Check Received Vouchers at the SRI** is on by default. It asks the SRI about every uploaded XML and drops vouchers that are not authorized or were voided. Turn it off only when the SRI cannot be reached. Access keys pasted without an XML are still fetched.
- **Default Expense Account** is used on bill lines whose product is unknown. Leave it empty to use the default account of the purchase journal.
- **Default Support Type (SRI)** is copied to each imported bill. The default value is **01 - VAT tax credit for purchases of goods and services other than inventory and fixed assets**. On the bill the field is **Support Type (SRI)** and it can be changed.
