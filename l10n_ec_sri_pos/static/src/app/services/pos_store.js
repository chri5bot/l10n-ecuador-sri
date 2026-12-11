import {PosStore} from "@point_of_sale/app/services/pos_store";
import {patch} from "@web/core/utils/patch";

patch(PosStore.prototype, {
    get isEcSri() {
        return Boolean(this.config._l10n_ec_sri_enabled);
    },
    // @Override
    getDefaultPartnerId() {
        if (this.isEcSri) {
            return this.config._l10n_ec_final_consumer_id;
        }
        return super.getDefaultPartnerId(...arguments);
    },
});
