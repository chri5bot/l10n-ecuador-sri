import {AlertDialog} from "@web/core/confirmation_dialog/confirmation_dialog";
import {_t} from "@web/core/l10n/translation";
import {patch} from "@web/core/utils/patch";
import OrderPaymentValidation from "@point_of_sale/app/utils/order_payment_validation";
import {
    FINAL_CONSUMER_MAX_TOTAL,
    isFinalConsumer,
} from "@l10n_ec_sri_pos/app/utils/ec_sri";

patch(OrderPaymentValidation.prototype, {
    // @Override
    // eslint-disable-next-line no-unused-vars
    async isOrderValid(isForceValidate) {
        const valid = await super.isOrderValid(...arguments);
        if (!valid || !this.pos.isEcSri) {
            return valid;
        }
        const partner = this.order.getPartner();
        if (partner && !partner.vat) {
            this.pos.editPartner(partner);
            this.pos.dialog.add(AlertDialog, {
                title: _t("Missing identification"),
                body: _t(
                    "This customer needs a cédula, RUC or passport for the invoice."
                ),
            });
            return false;
        }
        const total = this.pos.currency.round(this.order.priceIncl);
        if (isFinalConsumer(partner) && total > FINAL_CONSUMER_MAX_TOTAL) {
            this.pos.dialog.add(AlertDialog, {
                title: _t("Consumidor final limit"),
                body: _t(
                    "Sales to consumidor final cannot exceed USD 50. Identify the customer with a cédula, RUC or passport."
                ),
            });
            return false;
        }
        return valid;
    },
});
