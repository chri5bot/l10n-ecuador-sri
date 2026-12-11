The company country is Ecuador. In the **Ecuador SRI** section of the accounting settings, set **SRI Environment** to **Production** to send invoices to the real SRI, or **Testing (celcer)** for the test environment. Leave **SRI Endpoint Override** empty and **Use SRI Simulator (development)** off. Keep an active signing certificate.

On the point of sale, set the invoice journal to a sales journal with **Electronic Invoicing (SRI)** on, and set that journal's establishment and emission point (3 digits each). Saving the point of sale without them is refused: "The invoice journal %s issues SRI documents: set its establishment and emission point before using it in a point of sale." Spanish: "El diario de facturas %s emite documentos del SRI: define su establecimiento y punto de emisión antes de usarlo en un punto de venta."

On every payment method of that point of sale, set **Payment Method (SRI)** (Spanish: **Forma de pago (SRI)**). A cash method with an empty value receives code 01 (no use of the financial system). Other methods stay empty until someone sets them.

Customers who are not the final consumer need an identification number on the contact.
