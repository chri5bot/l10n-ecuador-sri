The company needs the SRI setup used to sign invoices.

- Set **SRI Environment** to **Testing (celcer)** or **Production**. **Production** uses the real SRI when **SRI Endpoint Override** is empty and **Use SRI Simulator (development)** is off. The fields are in the **Ecuador SRI** section of the accounting settings, visible for a company in Ecuador and for the group **SRI Manager**.
- Upload an active signing certificate that has not expired. The path named by the module is Invoicing > Configuration > SRI Ecuador > Certificates.
- Set a 13-digit RUC on the company tax ID, and a street address on the company.

On each outgoing operation type, open the group **Dispatch Guide (SRI)**.

- Turn on **Dispatch Guide (SRI)**.
- Set **Dispatch Entity** and **Dispatch Emission Point**, 3 digits each.
- Set **Last Dispatch Guide Number** when the series already has numbers issued outside Odoo. The next guide is that number plus one. The value cannot go below a number already issued from this operation type.

Two operation types of the same company cannot share one establishment and emission point. After a guide exists, that establishment and emission point cannot change.

**Email Authorized Documents** is on by default. While it is on, set **Authorized Dispatch Guide Email** in the same **Ecuador SRI** section. The template field is hidden while the option is off. The message is sent to the delivery partner's email. Without that email, nothing is sent.
