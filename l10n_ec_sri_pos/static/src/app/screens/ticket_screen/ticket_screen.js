import {AlertDialog} from "@web/core/confirmation_dialog/confirmation_dialog";
import {_t} from "@web/core/l10n/translation";
import {patch} from "@web/core/utils/patch";
import {TicketScreen} from "@point_of_sale/app/screens/ticket_screen/ticket_screen";
import {isFinalConsumer} from "@l10n_ec_sri_pos/app/utils/ec_sri";

patch(TicketScreen.prototype, {
    // @Override
    async onDoRefund() {
        const order = this.getSelectedOrder();
        if (this.pos.isEcSri && order && isFinalConsumer(order.getPartner())) {
            this.dialog.add(AlertDialog, {
                title: _t("Refund not allowed"),
                body: _t(
                    "Since 2026 the SRI does not allow voiding or issuing credit notes on invoices to consumidor final."
                ),
            });
            return;
        }
        return super.onDoRefund(...arguments);
    },
});
