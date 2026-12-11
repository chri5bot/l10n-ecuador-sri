import * as Chrome from "@point_of_sale/../tests/pos/tours/utils/chrome_util";
import * as Dialog from "@point_of_sale/../tests/generic_helpers/dialog_util";
import * as PaymentScreen from "@point_of_sale/../tests/pos/tours/utils/payment_screen_util";
import * as ProductScreen from "@point_of_sale/../tests/pos/tours/utils/product_screen_util";
import * as ReceiptScreen from "@point_of_sale/../tests/pos/tours/utils/receipt_screen_util";
import * as TicketScreen from "@point_of_sale/../tests/pos/tours/utils/ticket_screen_util";
import {registry} from "@web/core/registry";

function receiptText(selector, check, description) {
    return {
        content: `the receipt shows ${description}`,
        trigger: `.pos-receipt ${selector}`,
        run: ({anchor}) => {
            const text = anchor.textContent.trim().replace(/\s+/g, " ");
            if (!check(text)) {
                throw new Error(`Receipt ${description} is wrong: "${text}"`);
            }
        },
    };
}

registry.category("web_tour.tours").add("l10n_ec_sri_pos_tour", {
    steps: () =>
        [
            Chrome.startPoS(),
            Dialog.confirm("Open Register"),

            // S4: the customer of a new order is consumidor final and the invoice is forced.
            ProductScreen.addOrderline("Cafe", "1"),
            {
                content: "the default customer is consumidor final",
                trigger: ".product-screen .set-partner:contains('Consumidor final')",
            },
            ProductScreen.clickPayButton(),
            PaymentScreen.isInvoiceButtonChecked(),
            {
                content: "the cashier cannot turn the invoice off",
                trigger: ".payment-buttons .js_invoice[disabled]",
            },
            PaymentScreen.clickPaymentMethod("Cash"),
            PaymentScreen.clickValidate(),

            // S8: the receipt carries the invoice number, access key and environment.
            ReceiptScreen.isShown(),
            receiptText(
                ".l10n-ec-sri-number",
                (text) => /^\d{3}-\d{3}-\d{9}$/.test(text),
                "the invoice number"
            ),
            receiptText(
                ".l10n-ec-sri-access-key",
                (text) => /^\d{49}$/.test(text),
                "the 49-digit access key"
            ),
            receiptText(
                ".l10n-ec-sri-environment",
                (text) => text === "Testing",
                "the environment"
            ),
            receiptText(
                ".l10n-ec-sri-consult",
                (text) =>
                    text ===
                    "Check your invoice on the SRI portal with the access key.",
                "the SRI portal hint"
            ),
            {
                content:
                    "the receipt has no self-invoicing QR: the sale is already invoiced",
                trigger: ".pos-receipt .l10n-ec-sri-access-key",
                run: () => {
                    if (document.querySelector(".pos-receipt .pos-receipt-qr")) {
                        throw new Error('The receipt still offers "Need an invoice?"');
                    }
                },
            },
            ReceiptScreen.clickNextOrder(),

            // S9: a sale to consumidor final cannot be refunded.
            ...ProductScreen.clickRefund(),
            TicketScreen.selectOrder("001"),
            ProductScreen.clickNumpad("1"),
            TicketScreen.confirmRefund(),
            Dialog.is({title: "Refund not allowed"}),
            Dialog.bodyIs(
                "Since 2026 the SRI does not allow voiding or issuing credit notes on invoices to consumidor final."
            ),
            Dialog.confirm(),
            Chrome.clickRegister(),

            // S5: above USD 50 consumidor final is blocked, exactly the limit is not.
            ProductScreen.addOrderline("Cafe", "5"),
            ProductScreen.clickPayButton(),
            PaymentScreen.clickPaymentMethod("Cash"),
            PaymentScreen.clickValidate(),
            Dialog.is({title: "Consumidor final limit"}),
            Dialog.bodyIs(
                "Sales to consumidor final cannot exceed USD 50. Identify the customer with a cédula, RUC or passport."
            ),
            Dialog.confirm(),
            PaymentScreen.clickBack(),

            // S6: a customer without identification number is blocked and its form opens.
            ProductScreen.clickPartnerButton(),
            ProductScreen.clickCustomer("Cliente sin cedula"),
            ProductScreen.clickPayButton(),
            PaymentScreen.clickValidate(),
            Dialog.is({title: "Missing identification"}),
            Dialog.bodyIs(
                "This customer needs a cédula, RUC or passport for the invoice."
            ),
            {
                content: "the customer form shows the identification type and number",
                trigger: ".o_form_view [name='l10n_latam_identification_type_id']",
            },
            {
                content:
                    "the customer form labels type and number as the identification",
                trigger: ".o_form_view label:contains('Identification Number')",
            },
        ].flat(),
});
