The company needs the SRI setup used to sign invoices.

- Set **SRI Environment** to **Testing (pruebas)** or **Production (producción)** in the **Ecuador SRI** section of the accounting settings, visible when the company's fiscal country is Ecuador. **Production (producción)** connects to the real SRI. **Testing (pruebas)** connects to the SRI testing service unless **SRI Development Mode** is on and the `SRI_FAKE_URL` environment variable is set.
- Upload an active signing certificate that has not expired in **Invoicing > Configuration > SRI Certificates**, or open **Manage certificates** in the **Ecuador SRI** section. Both require the **SRI Electronic Invoicing Manager** group.
- Set a 13-digit RUC on the company tax ID, and a street address on the company.

On each outgoing operation type, open the group **Dispatch Guide (SRI)**.

- Turn on **Dispatch Guide (SRI)**.
- Set **Dispatch Entity** and **Dispatch Emission Point**, 3 digits each.
- Set **Last Dispatch Guide Number** when the series already has numbers issued outside Odoo. The next guide is that number plus one. The value cannot go below a number already issued from this operation type.

Two operation types of the same company cannot share one establishment and emission point. After a guide exists, that establishment and emission point cannot change.

**Email Authorized Documents** in the **Ecuador SRI** section is on by default. While it is on, an authorized guide is emailed with the template **SRI: authorized dispatch guide** to the delivery partner's email address, with the authorized XML and the RIDE attached. Without that email address, nothing is sent.
