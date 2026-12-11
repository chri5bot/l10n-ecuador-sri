import {PaymentScreen} from "@point_of_sale/app/screens/payment_screen/payment_screen";
import {patch} from "@web/core/utils/patch";

patch(PaymentScreen.prototype, {
    // @Override
    onMounted() {
        super.onMounted(...arguments);
        if (this.pos.isEcSri) {
            this.currentOrder.setToInvoice(true);
        }
    },
    // @Override
    async toggleIsToInvoice() {
        // Every sale is an SRI invoice: the cashier cannot turn it off.
        if (this.pos.isEcSri) {
            return;
        }
        return super.toggleIsToInvoice(...arguments);
    },
});
