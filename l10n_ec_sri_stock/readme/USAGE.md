Open a delivery in state Done whose operation type has **Dispatch Guide (SRI)** on. On the **Dispatch Guide** tab, fill **Carrier**, **Vehicle Plate**, **Transport Start**, **Transport End**, and **Transfer Reason**. **Transfer Reason** defaults to Venta. **Route** is optional.

**Carrier** must be a partner with a RUC, cédula, passport, or foreign identification.

**Supporting Invoice** is optional. When the delivery's source document has exactly one posted customer invoice of document type 01, for the same customer and the same company, that invoice is proposed. Any posted customer invoice can be chosen instead. The guide reports it as document code 01, with its number and date. The authorization number is included only when that invoice is already authorized.

The goods leave from the warehouse address of the operation type, or from the company address when the warehouse has none. That address is the departure and the establishment address. The recipient is the delivery's partner, and needs an identification number and an address. The lines are the delivered quantities of the done moves, added per product in the product's unit of measure.

## Buttons

**Issue Dispatch Guide** numbers the guide, signs it, and queues it for the SRI. **Dispatch Guide No.** and **Dispatch Guide Date** are stored on the delivery and do not change.

**Send to SRI** sends a guide that is already signed. **Check authorization** queries a guide that was sent, is in process, or had a communication error. **Retry (same key)** is shown when the SRI returned the guide or did not authorize it. Fix the transport data, then retry. The number, the date, and the access key stay the same.

**Download XML** downloads the authorized file, or the signed file when the guide is not authorized yet. **Regenerate RIDE** rebuilds the PDF of an authorized guide. The RIDE lists the carrier, the plate, the departure, the transport dates, the recipient, the reason, the route, the supporting invoice, and the items. It has no prices and no totals.

**Mark as voided in SRI** is shown to an **SRI Electronic Invoicing Manager** on an authorized guide. The wizard asks for **Voided On** and an optional **Reference or Reason**, then **Mark as voided**. It records a void already done in the SRI portal. It does not send an annulment. The number and the access key stay, the transport data stays locked, and the guide cannot be issued again. A new guide needs a new delivery.

Once a guide exists, the recipient, the carrier, the transport fields, and the supporting invoice are read-only. They can be edited when the SRI returned the guide or did not authorize it. A communication error leaves them locked.

The delivery list can be filtered with **SRI Rejected**, **SRI Voided**, and **SRI Pending**. The SRI document shows the delivery in **Picking**.

Warehouse users see the dispatch guide buttons on the delivery form. Warehouse users and **SRI Electronic Invoicing Manager** users can issue, send, query, retry, and regenerate the RIDE. Other users get "Only warehouse users and SRI managers can work with dispatch guides." Spanish: "Solo los usuarios de bodega y los gestores del SRI pueden trabajar con guías de remisión."

## Status banners

The delivery form shows a banner when the guide needs attention (returned, not authorized, or automatic processing stopped), with the latest SRI messages. It also shows a banner when the guide was voided in the SRI portal.

## What the module refuses

Each refusal shows a message that says what to fix; the Spanish text is in the `es` and `es_EC` translations. Issuing a guide is refused until:

- dispatch guides are enabled on the operation type and its series are set;
- the delivery is validated and has delivered quantities;
- the company has a 13-digit RUC, a street address, and an active, unexpired signing certificate;
- the carrier (with a RUC, cédula, passport, or foreign identification), the vehicle plate, the transport start and end dates, and the transfer reason are set;
- the transport start date is not before the dispatch guide issue date, and the transport end date is not before the transport start date;
- the recipient has an identification and an address;
- the departure address (warehouse or company) is set;
- the supporting invoice, when one is chosen, is posted, has a number, and its date is not after the dispatch guide issue date.

A delivery that already has a guide cannot get a second one: use **Retry (same key)** when the SRI returned it. Once a guide is signed, sent, or authorized, its recipient, carrier, transport fields, and supporting invoice are locked. An authorized guide cannot be cancelled until it is marked as voided in the SRI.
