A new order starts with the final consumer (identification 9999999999999). That partner is loaded even when the point of sale loads only some contacts.

On the payment screen, **Invoice** is on and the cashier cannot turn it off. A paid order that reaches the server without the invoice flag is invoiced anyway. A draft order is not.

The posted invoice uses the payment method that paid the most, after the change given back is subtracted. Amounts are compared by absolute value, so a refund uses the method that returned the most. The first payment wins a tie.

## Receipt and the order form

When the invoice already has an access key, the receipt shows the invoice number (three digits, three digits, nine digits), the environment, the 49-digit access key, and "Check your invoice on the SRI portal with the access key." Spanish: "Consulta tu factura en el portal del SRI con la clave de acceso."

The environment line is **Production** (Spanish: **Producción**) when the document environment is production. Any other value, including an empty one, shows **Testing** (Spanish: **Pruebas**).

With no access key yet, the receipt shows "Invoice pending issuance." Spanish: "Factura pendiente de emisión."

The self-invoicing QR is hidden, because the sale is already invoiced.

On the point of sale order in the backend, the form shows **Invoice Number**, **SRI Status**, and **Access Key** once the invoice exists.

## Refunds

Refunding an invoiced order of an identified customer posts a credit note (document 04) linked to the original invoice. The reason is "Devolución en punto de venta".

Refunding an order invoiced to the final consumer is blocked on the ticket screen, on the server, and from the backend refund. The dialog title is **Refund not allowed** (Spanish: **Devolución no permitida**). The message is "Since 2026 the SRI does not allow voiding or issuing credit notes on invoices to consumidor final." Spanish: "Desde 2026 el SRI no permite anular ni emitir notas de crédito sobre facturas a consumidor final." The server stores nothing.

## Refusals

Opening the session while a payment method has no **Payment Method (SRI)**: "Set the SRI payment method (forma de pago) of these payment methods before opening the session: %s." Spanish: "Define la forma de pago del SRI de estos métodos de pago antes de abrir la sesión: %s."

Validating an order whose customer has no identification number opens the customer form. The dialog title is **Missing identification** (Spanish: **Falta la identificación**). The message is "This customer needs a cédula, RUC or passport for the invoice." Spanish: "Este cliente necesita su cédula, RUC o pasaporte para la factura." The server refuses the same order with the same message and stores nothing.

Validating an order to the final consumer above USD 50.00 is blocked. Exactly USD 50.00 is allowed. The dialog title is **Consumidor final limit** (Spanish: **Límite de consumidor final**). The message is "Sales to consumidor final cannot exceed USD 50. Identify the customer with a cédula, RUC or passport." Spanish: "Las ventas a consumidor final no pueden superar USD 50. Identifica al cliente con su cédula, RUC o pasaporte." The server uses the same message and stores nothing.

An order that mixes returned lines with new products is refused when it reaches the server. The ticket screen does not show this message. The message is "An order cannot mix returns and new products. Record the return and the new sale separately." Spanish: "Una venta no puede mezclar devoluciones y productos nuevos. Registra la devolución y la nueva venta por separado." The server stores nothing.
